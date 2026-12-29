/* === ASSISTENTE SUSPENSO DO MANUAL (GEMINI API) — COMPARTILHADO ENTRE / E /APP === */
(function () {
  if (window.__vmHelpWidgetInit) return;
  window.__vmHelpWidgetInit = true;

  const base = (() => {
    const path = window.location.pathname
      .replace(/\/(app|entrar|cadastro|admin|index\.html).*$/, "")
      .replace(/\/+$/, "");
    return path === "" || path === "/" ? "" : path;
  })();

  const isInApp = Boolean(document.getElementById("tab-manual"));
  const helpHistory = [];

  function esc(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function renderMiniMd(raw) {
    if (typeof window.renderMarkdown === "function") {
      return window.renderMarkdown(raw);
    }
    const inline = (txt) =>
      esc(txt)
        .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, "<code>$1</code>");

    const lines = String(raw || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inUl = false;
    let inOl = false;
    const closeLists = () => {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (inOl) { out.push("</ol>"); inOl = false; }
    };
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) { closeLists(); continue; }
      const mH = line.match(/^#{1,4}\s+(.+)$/);
      if (mH) { closeLists(); out.push(`<p><strong>${inline(mH[1])}</strong></p>`); continue; }
      const mUl = line.match(/^[-*•]\s+(.+)$/);
      if (mUl) {
        if (inOl) { out.push("</ol>"); inOl = false; }
        if (!inUl) { out.push("<ul>"); inUl = true; }
        out.push(`<li>${inline(mUl[1])}</li>`);
        continue;
      }
      const mOl = line.match(/^\d+\.\s+(.+)$/);
      if (mOl) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        if (!inOl) { out.push("<ol>"); inOl = true; }
        out.push(`<li>${inline(mOl[1])}</li>`);
        continue;
      }
      closeLists();
      out.push(`<p>${inline(line)}</p>`);
    }
    closeLists();
    return out.join("");
  }

  // Cria botão flutuante e painel suspenso à direita
  const fab = document.createElement("button");
  fab.type = "button";
  fab.id = "vm-help-fab";
  fab.className = "vm-help-fab";
  fab.setAttribute("aria-label", "Abrir Assistente do Manual");
  fab.innerHTML = '<span class="vm-help-fab-dot">?</span><span>Ajuda · Manual</span>';

  const panel = document.createElement("aside");
  panel.id = "vm-help-panel";
  panel.className = "vm-help-panel hidden";
  panel.setAttribute("aria-label", "Assistente de Ajuda do Vade Mecum Pro");

  const openManualHref = `${base}/app?tab=manual`;
  panel.innerHTML = `
    <div class="vm-help-head">
      <div>
        <div class="vm-help-head-title">📖 Assistente do Manual</div>
        <div class="vm-help-head-sub">Gemini IA • Tire dúvidas sobre como usar o sistema</div>
      </div>
      <div class="vm-help-head-actions">
        <button type="button" class="vm-help-head-btn" id="vm-help-open-manual">Manual</button>
        <button type="button" class="vm-help-head-btn" id="vm-help-close" title="Fechar">✕</button>
      </div>
    </div>
    <div class="vm-help-quick">
      <button type="button" class="vm-help-chip" data-hq="Como exportar uma resposta do agente para PDF?">Exportar PDF</button>
      <button type="button" class="vm-help-chip" data-hq="Reabrir uma consulta do histórico gasta minha cota?">Histórico e cota</button>
      <button type="button" class="vm-help-chip" data-hq="Qual a diferença entre Agente GraphRAG e Busca Híbrida?">Agente vs Busca</button>
      <button type="button" class="vm-help-chip" data-hq="Como assinar o plano PRO ou Premium no Asaas?">Planos e Asaas</button>
      <button type="button" class="vm-help-chip" data-hq="O que significam as cores e setas do grafo?">Cores do grafo</button>
    </div>
    <div class="vm-help-messages" id="vm-help-messages">
      <div class="vm-help-msg assistant">
        <p>Olá! Sou o <strong>Assistente do Manual do Vade Mecum Pro</strong>.</p>
        <p>Pergunte como usar o Agente GraphRAG, o histórico estilo ChatGPT, exportação em PDF, Busca Híbrida, Explorador de Grafo, Diff ou planos Asaas.</p>
      </div>
    </div>
    <form class="vm-help-form" id="vm-help-form">
      <input
        type="text"
        id="vm-help-input"
        class="vm-help-input"
        placeholder="Ex.: como filtrar o grafo ou assinar o PRO?"
        autocomplete="off"
        required
      />
      <button type="submit" class="vm-help-send" id="vm-help-send">Enviar</button>
    </form>
    <div class="vm-help-footnote">Não consome sua cota de consultas jurídicas • Baseado no Manual Oficial</div>
  `;

  document.body.appendChild(fab);
  document.body.appendChild(panel);

  const msgsEl = panel.querySelector("#vm-help-messages");
  const formEl = panel.querySelector("#vm-help-form");
  const inputEl = panel.querySelector("#vm-help-input");
  const sendBtn = panel.querySelector("#vm-help-send");

  function openManualAt(chapterId = "") {
    if (isInApp && typeof window.openManualChapter === "function") {
      window.openManualChapter(chapterId);
      panel.classList.add("hidden");
    } else {
      const target = chapterId
        ? `${openManualHref}&chapter=${encodeURIComponent(chapterId)}`
        : openManualHref;
      window.location.href = target;
    }
  }

  function goToAppTab(tabId) {
    if (isInApp && typeof window.switchTabFromInline === "function") {
      window.switchTabFromInline(tabId);
      panel.classList.add("hidden");
    } else {
      window.location.href = `${base}/app?tab=${encodeURIComponent(tabId)}`;
    }
  }

  function togglePanel(forceOpen = null) {
    const shouldOpen = forceOpen === null ? panel.classList.contains("hidden") : Boolean(forceOpen);
    panel.classList.toggle("hidden", !shouldOpen);
    if (shouldOpen) inputEl.focus();
  }

  window.openHelpWidget = function openHelpWidget(prefill = "") {
    togglePanel(true);
    if (prefill) {
      inputEl.value = prefill;
      inputEl.focus();
    }
  };

  fab.addEventListener("click", () => togglePanel());
  panel.querySelector("#vm-help-close").addEventListener("click", () => togglePanel(false));
  panel.querySelector("#vm-help-open-manual").addEventListener("click", () => openManualAt(""));

  panel.querySelectorAll(".vm-help-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      inputEl.value = chip.dataset.hq || "";
      formEl.requestSubmit();
    });
  });

  function appendMsg(role, html) {
    const div = document.createElement("div");
    div.className = `vm-help-msg ${role}`;
    div.innerHTML = html;
    msgsEl.appendChild(div);
    msgsEl.scrollTop = msgsEl.scrollHeight;
    return div;
  }

  formEl.addEventListener("submit", async (e) => {
    e.preventDefault();
    const pergunta = inputEl.value.trim();
    if (!pergunta) return;
    inputEl.value = "";
    appendMsg("user", esc(pergunta));
    sendBtn.disabled = true;
    const loading = appendMsg("assistant", "<p>Consultando o Manual Oficial com Gemini...</p>");

    try {
      const res = await fetch(`${base}/api/help/ask`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pergunta, historico: helpHistory.slice(-6) }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Erro HTTP ${res.status}`);
      }
      helpHistory.push({ role: "user", content: pergunta });
      helpHistory.push({ role: "assistant", content: String(data.answer || "") });

      const refs = data.capitulos_relacionados || [];
      let refsHtml = "";
      if (refs.length || data.tab_sugerida) {
        const chapBtns = refs
          .slice(0, 2)
          .map(
            (c) =>
              `<button type="button" class="vm-help-ref-btn" data-open-ch="${esc(c.id)}">${esc(c.icone)} Cap. ${c.numero}: ${esc(c.titulo.slice(0, 28))}</button>`
          )
          .join("");
        const tabBtn =
          data.tab_sugerida && data.acao_sugerida
            ? `<button type="button" class="vm-help-ref-btn go-tab" data-go-tab="${esc(data.tab_sugerida)}">${esc(data.acao_sugerida)} →</button>`
            : "";
        refsHtml = `<div class="vm-help-refs">${chapBtns}${tabBtn}</div>`;
      }
      const modeLabel =
        data.modo === "gemini"
          ? `Respondido via Gemini (${esc(data.modelo || "flash-lite")}) • Manual Oficial`
          : "Respondido diretamente pelo índice do Manual Oficial";

      loading.remove();
      const msgNode = appendMsg(
        "assistant",
        `${renderMiniMd(data.answer)}${refsHtml}<div class="vm-help-meta-note">${modeLabel}</div>`
      );
      msgNode.querySelectorAll("[data-open-ch]").forEach((b) => {
        b.addEventListener("click", () => openManualAt(b.dataset.openCh));
      });
      msgNode.querySelectorAll("[data-go-tab]").forEach((b) => {
        b.addEventListener("click", () => goToAppTab(b.dataset.goTab));
      });
    } catch (err) {
      loading.remove();
      appendMsg("assistant", `<p style="color:var(--err,#c53030)">${esc(err.message)}</p>`);
    } finally {
      sendBtn.disabled = false;
      inputEl.focus();
    }
  });
})();
