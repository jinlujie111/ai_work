(() => {
  const TOKEN_KEY = "weishu_token";
  let currentId = null;
  let currentWork = null;
  let pollTimer = null;

  const $ = (id) => document.getElementById(id);

  /** 子路径部署：https://instockdetail.com/ai_work/weishu → 前缀 /ai_work/weishu；本地根路径为空 */
  function apiBase() {
    const hinted = (document.body && document.body.dataset.publicBase) || "";
    const path = location.pathname || "";
    if (hinted && path.indexOf(hinted) === 0) {
      return hinted.replace(/\/$/, "");
    }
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

  function openTokenDialog() {
    $("token-input").value = token();
    $("token-dialog").showModal();
  }

  function show(view) {
    $("view-home").classList.toggle("hidden", view !== "home");
    $("view-work").classList.toggle("hidden", view !== "work");
    if (view === "home") {
      setRunStrip("idle", "就绪", "写一句灵感，生成可发抖音/头条的图文组");
      clearThumb();
      updatePipe(null);
    }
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
    return s === "story_generating" || s === "cards_generating" || s === "draft";
  }

  function setRunStrip(mode, title, sub) {
    const strip = $("run-strip");
    strip.className = `run-strip ${mode || "idle"}`;
    $("run-title").textContent = title;
    $("run-sub").textContent = sub || "";
  }

  function updatePipe(status) {
    const pipe = $("work-pipe");
    if (!pipe) return;
    const nodes = {
      story: pipe.querySelector('[data-step="story"]'),
      cards: pipe.querySelector('[data-step="cards"]'),
      publish: pipe.querySelector('[data-step="publish"]'),
    };
    Object.values(nodes).forEach((el) => {
      if (el) el.className = "";
    });
    if (!status) return;

    const mark = (key, cls) => {
      if (nodes[key]) nodes[key].className = cls;
    };

    if (["draft", "story_generating", "story_failed"].includes(status)) {
      mark("story", status === "story_failed" ? "wait-you" : "on");
    } else if (status === "story_ready") {
      mark("story", "wait-you");
    } else if (["story_approved", "cards_generating", "cards_failed"].includes(status)) {
      mark("story", "done");
      mark("cards", status === "cards_failed" ? "wait-you" : "on");
    } else if (status === "cards_ready") {
      mark("story", "done");
      mark("cards", "wait-you");
    } else if (["cards_approved", "publish_ready"].includes(status)) {
      mark("story", "done");
      mark("cards", "done");
      mark("publish", "on");
    } else if (status === "done") {
      mark("story", "done");
      mark("cards", "done");
      mark("publish", "done");
    }
  }

  function clearThumb() {
    const bar = $("thumbbar");
    const inner = $("thumbbar-inner");
    inner.innerHTML = "";
    bar.classList.add("hidden");
    document.body.classList.remove("has-thumb");
  }

  function setThumb(buttons) {
    const bar = $("thumbbar");
    const inner = $("thumbbar-inner");
    inner.innerHTML = "";
    if (!buttons || !buttons.length) {
      clearThumb();
      return;
    }
    buttons.forEach((b) => {
      const src = $(b.id);
      if (!src || src.style.display === "none" || src.classList.contains("hidden")) return;
      const clone = src.cloneNode(true);
      clone.id = "";
      clone.disabled = !!src.disabled;
      clone.addEventListener("click", (ev) => {
        ev.preventDefault();
        if (src.disabled) return;
        src.click();
      });
      inner.appendChild(clone);
    });
    if (!inner.children.length) {
      clearThumb();
      return;
    }
    bar.classList.remove("hidden");
    document.body.classList.add("has-thumb");
  }

  function syncThumbForStatus(status) {
    if (status === "story_ready") {
      setThumb([
        { id: "btn-reject-story" },
        { id: "btn-approve-story" },
      ]);
      return;
    }
    if (status === "cards_ready" || status === "cards_failed") {
      setThumb([
        { id: "btn-recompose-cards" },
        { id: "btn-regen-cards" },
        { id: "btn-approve-cards" },
      ]);
      return;
    }
    if (status === "publish_ready") {
      setThumb([
        { id: "btn-copy-title" },
        { id: "btn-download-zip" },
      ]);
      return;
    }
    clearThumb();
  }

  function syncRunForWork(w) {
    const s = w.status;
    const progress = w.progress_message || "";
    if (s === "story_generating" || s === "draft") {
      setRunStrip("running", "正在写故事", progress || "大约十几秒");
    } else if (s === "story_ready") {
      setRunStrip("needs", "1 件事在等你", "审故事：通过后才会分镜出图");
    } else if (s === "story_failed") {
      setRunStrip("failed", "故事失败", w.error_message || "可打回或重写");
    } else if (s === "cards_generating" || s === "story_approved") {
      const cards = w.cards || [];
      const ready = cards.filter((c) => c.image_url || c.status === "ready").length;
      const total = cards.length || "…";
      setRunStrip(
        "running",
        "正在分镜出图",
        progress || `已就绪 ${ready}/${total}`
      );
    } else if (s === "cards_ready") {
      setRunStrip("needs", "1 件事在等你", "审图文：通过后打包发布素材");
    } else if (s === "cards_failed") {
      setRunStrip("failed", "部分出图失败", progress || "可单卡重画或整组重来");
    } else if (s === "publish_ready") {
      setRunStrip("idle", "可发布", "复制文案，下载 ZIP，去抖音/头条发出");
    } else if (s === "done") {
      setRunStrip("idle", "已完成", "这组已标记发布完成");
    } else {
      setRunStrip("idle", statusLabel(s), progress);
    }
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
        li.innerHTML = `<div class="t">${escapeHtml(w.title || w.inspiration.slice(0, 24) || "#" + w.id)}</div>
          <div class="s">${statusLabel(w.status)} · #${w.id}</div>`;
        li.onclick = () => openWork(w.id);
        ul.appendChild(li);
      });
    } catch (e) {
      console.warn(e);
    }
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function stopPoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPoll() {
    stopPoll();
    pollTimer = setInterval(() => {
      if (currentId) refreshWork(currentId, false);
    }, 2500);
  }

  async function openWork(id) {
    currentId = id;
    show("work");
    await refreshWork(id, true);
    startPoll();
  }

  async function refreshWork(id, scrollCards) {
    try {
      const w = await api(`/api/works/${id}`);
      currentWork = w;
      renderWork(w, scrollCards);
    } catch (e) {
      $("work-error").textContent = e.message;
      $("work-error").classList.remove("hidden");
      setRunStrip("failed", "加载失败", e.message);
    }
  }

  function renderWork(w, scrollCards) {
    const pill = $("work-status");
    pill.textContent = statusLabel(w.status);
    pill.classList.toggle("needs", ["story_ready", "cards_ready"].includes(w.status));
    $("work-progress").textContent = w.progress_message || "";
    if (w.error_message) {
      $("work-error").textContent = w.error_message;
      $("work-error").classList.remove("hidden");
    } else {
      $("work-error").classList.add("hidden");
    }

    updatePipe(w.status);
    syncRunForWork(w);

    const showStory =
      w.story &&
      [
        "story_ready",
        "story_approved",
        "cards_generating",
        "cards_ready",
        "cards_failed",
        "publish_ready",
        "done",
        "story_failed",
      ].includes(w.status);
    $("panel-story").classList.toggle("hidden", !showStory);
    if (showStory) {
      $("story-title").textContent = w.title || "（无标题）";
      $("story-body").textContent = w.story || "";
      const topics = $("story-topics");
      topics.innerHTML = "";
      (w.topics || []).forEach((t) => {
        const span = document.createElement("span");
        span.textContent = "#" + t;
        topics.appendChild(span);
      });
    }

    $("btn-approve-story").style.display = w.status === "story_ready" ? "" : "none";
    $("btn-reject-story").style.display = w.status === "story_ready" ? "" : "none";
    $("btn-regen-story").style.display =
      w.status === "story_ready" || w.status === "story_failed" ? "" : "none";

    const showCards =
      (w.cards && w.cards.length > 0) || w.status === "cards_generating";
    $("panel-cards").classList.toggle(
      "hidden",
      !(
        showCards &&
        [
          "cards_generating",
          "cards_ready",
          "cards_failed",
          "publish_ready",
          "done",
          "story_approved",
        ].includes(w.status)
      )
    );
    if (w.cards && w.cards.length) {
      const ready = w.cards.filter((c) => c.image_url || c.status === "ready").length;
      const total = w.cards.length;
      if (w.status === "cards_generating") {
        $("cards-count").textContent = `出图中 ${ready}/${total} · 约每张 10～20 秒`;
      } else {
        $("cards-count").textContent = `${ready}/${total} 张已就绪`;
      }
      renderCards(w.cards, scrollCards, w.status);
    } else {
      $("cards-scroller").innerHTML = `<div class="muted" style="padding:12px">${escapeHtml(
        w.progress_message || "准备中…"
      )}</div>`;
    }

    const showPub = ["publish_ready", "done"].includes(w.status);
    $("panel-publish").classList.toggle("hidden", !showPub);
    if (showPub) {
      $("btn-download-zip").href = url(`/api/works/${w.id}/publish.zip`);
      $("btn-download-zip").onclick = async (ev) => {
        ev.preventDefault();
        try {
          const res = await api(`/api/works/${w.id}/publish.zip`);
          const blob = await res.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `weishu_${w.id}.zip`;
          a.click();
          URL.revokeObjectURL(url);
        } catch (e) {
          alert(e.message);
        }
      };
    }

    syncThumbForStatus(w.status);
  }

  function renderCards(cards, scrollCards, workStatus) {
    const scroller = $("cards-scroller");
    const prevLeft = scroller.scrollLeft;
    const generating = workStatus === "cards_generating";
    scroller.innerHTML = "";
    cards.forEach((c) => {
      const el = document.createElement("article");
      el.className = "card-item";
      const imgSrc = c.image_url ? `${url(c.image_url)}?t=${Date.now()}` : "";
      let placeholder = "暂无图";
      if (generating && !imgSrc) placeholder = "排队出图中…";
      else if (c.status === "failed") placeholder = "出图失败，可点重画";
      else if (!imgSrc) placeholder = `暂无图 · ${c.status || ""}`;
      const regenDisabled = generating ? "disabled" : "";
      el.innerHTML = `
        ${imgSrc ? `<img src="${imgSrc}" alt="card ${c.index}" />` : `<div class="img-placeholder">${escapeHtml(placeholder)}</div>`}
        <div class="cap">${escapeHtml(c.caption || "（暂无旁白）")}</div>
        <div class="row">
          <span class="idx">#${c.index} · ${escapeHtml(imgSrc ? "ready" : c.status || "")}</span>
          <button type="button" class="ghost prompt" data-index="${c.index}" ${regenDisabled}>提示词</button>
          <button type="button" class="ghost regen" data-index="${c.index}" ${regenDisabled}>重画</button>
        </div>`;
      el.querySelector(".prompt").onclick = async () => {
        if (generating) {
          alert("整组出图进行中，请稍候再查看提示词");
          return;
        }
        try {
          await openPromptDialog(c.index);
        } catch (e) {
          alert(e.message);
        }
      };
      el.querySelector(".regen").onclick = async () => {
        if (generating) {
          alert("整组出图进行中，请等全部完成后再单卡重画");
          return;
        }
        try {
          await api(`/api/works/${currentId}/cards/${c.index}/regen`, { method: "POST" });
          await refreshWork(currentId, false);
        } catch (e) {
          alert(e.message);
        }
      };
      scroller.appendChild(el);
    });
    if (!scrollCards) scroller.scrollLeft = prevLeft;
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

  function tickClock() {
    const el = $("status-time");
    if (!el) return;
    const d = new Date();
    el.textContent = `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  // events
  $("btn-token").onclick = openTokenDialog;
  $("token-form").onsubmit = (ev) => {
    const val = ev.submitter && ev.submitter.value;
    if (val === "ok") setToken($("token-input").value);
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

  $("btn-back").onclick = () => {
    stopPoll();
    currentId = null;
    show("home");
    loadList();
  };

  $("btn-approve-story").onclick = async () => {
    try {
      await api(`/api/works/${currentId}/story/approve?with_images=true`, { method: "POST" });
      await refreshWork(currentId, true);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-reject-story").onclick = async () => {
    const reason = prompt("打回原因（可空）") || "";
    try {
      await api(`/api/works/${currentId}/story/reject`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      await refreshWork(currentId, false);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-regen-story").onclick = async () => {
    try {
      await api(`/api/works/${currentId}/story/regen`, { method: "POST" });
      await refreshWork(currentId, false);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-approve-cards").onclick = async () => {
    try {
      await api(`/api/works/${currentId}/cards/approve`, { method: "POST" });
      await refreshWork(currentId, false);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-recompose-cards").onclick = async () => {
    try {
      await api(`/api/works/${currentId}/cards/recompose`, { method: "POST" });
      await refreshWork(currentId, false);
      alert("旁白已重新压到图片上");
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-regen-cards").onclick = async () => {
    if (!confirm("整组重新分镜出图？")) return;
    try {
      await api(`/api/works/${currentId}/cards/generate?with_images=true`, { method: "POST" });
      await refreshWork(currentId, true);
    } catch (e) {
      alert(e.message);
    }
  };

  $("btn-copy-title").onclick = () => {
    if (currentWork) copyText(currentWork.title || "");
  };
  $("btn-copy-body").onclick = () => {
    if (!currentWork) return;
    const topics = (currentWork.topics || []).map((t) => "#" + t).join(" ");
    const body = [currentWork.story, topics].filter(Boolean).join("\n\n");
    copyText(body);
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

  tickClock();
  setInterval(tickClock, 30000);
  if (!token()) openTokenDialog();
  show("home");
  loadList();
})();
