/* Vade Mecum Pro — Frontend Interativo (Design System DG + Claro/Escuro + SaaS Multi-Usuários + Grafo Categórico) */

const APP_BASE = (() => {
  const path = window.location.pathname
    .replace(/\/(app|entrar|cadastro|admin|index\.html).*$/, "")
    .replace(/\/+$/, "");
  return path === "" || path === "/" ? "" : path;
})();

const state = {
  theme: "light",
  catalog: [],
  editions: [],
  activeEdition: "live",
  user: null,
  quota: null,
  requireAuth: true,
  googleClientId: "",
  taxonomy: { categories: [], relations: [] },
  activeCategories: new Set(),
  activeRelations: new Set(),
  lastGraphData: null,
  authMode: "login",
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

async function api(url, options = {}) {
  const target = url.startsWith("/") ? `${APP_BASE}${url}` : url;
  const res = await fetch(target, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    const msg =
      typeof detail === "object" && detail !== null
        ? detail.message || JSON.stringify(detail)
        : detail || `Erro HTTP ${res.status}`;
    const err = new Error(msg);
    err.status = res.status;
    err.payload = detail;
    throw err;
  }
  return data;
}

/* === TEMA CLARO / ESCURO === */
function applyTheme(theme) {
  state.theme = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", state.theme);
  localStorage.setItem("vademecum_theme", state.theme);
  const btn = $("#app-theme-toggle");
  if (btn) btn.textContent = state.theme === "dark" ? "☀️" : "🌙";
  renderGraphFilters();
  if (state.lastGraphData) {
    renderSvgGraph(state.lastGraphData.nodes, state.lastGraphData.edges);
  }
}

(function initTheme() {
  const saved = localStorage.getItem("vademecum_theme");
  const initial = saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  applyTheme(initial);
  $("#app-theme-toggle")?.addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });
})();

/* === NAVEGAÇÃO === */
function switchTab(tabId) {
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
  if (tabId === "account" && state.user) loadUserChats();
  if (tabId === "admin") {
    loadAdminConfig();
    loadAdminUsers();
  }
}

$$(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* === AUTENTICAÇÃO (E-MAIL/SENHA + GOOGLE OAUTH) === */
window.openAuthModal = function openAuthModal(mode = "login") {
  state.authMode = mode;
  $$(".auth-tab").forEach((t) => t.classList.toggle("active", t.dataset.authMode === mode));
  $("#auth-name-row").classList.toggle("hidden", mode !== "register");
  $("#auth-submit-btn").textContent = mode === "register" ? "Criar conta grátis" : "Entrar na conta";
  $("#auth-feedback").classList.add("hidden");
  $("#auth-modal").classList.remove("hidden");
  initGoogleSignInButton();
};

function closeAuthModal() {
  $("#auth-modal").classList.add("hidden");
}

$$(".auth-tab").forEach((tab) => {
  tab.addEventListener("click", () => window.openAuthModal(tab.dataset.authMode));
});
$("#btn-close-auth").addEventListener("click", closeAuthModal);
$("#btn-open-login").addEventListener("click", () => window.openAuthModal("login"));
$("#btn-open-register").addEventListener("click", () => window.openAuthModal("register"));
$("#btn-go-account").addEventListener("click", () => switchTab("account"));

let googleScriptLoaded = false;
function initGoogleSignInButton() {
  const wrap = $("#google-auth-wrap");
  if (!state.googleClientId) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");

  const renderBtn = () => {
    if (!window.google?.accounts?.id) return;
    window.google.accounts.id.initialize({
      client_id: state.googleClientId,
      callback: async (resp) => {
        try {
          await api("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential: resp.credential }),
          });
          closeAuthModal();
          await refreshAuth();
        } catch (err) {
          setFeedback($("#auth-feedback"), err.message, false);
        }
      },
    });
    const slot = $("#google-btn-slot");
    slot.innerHTML = "";
    window.google.accounts.id.renderButton(slot, {
      theme: state.theme === "dark" ? "filled_black" : "outline",
      size: "large",
      text: "continue_with",
      width: 340,
    });
  };

  if (!googleScriptLoaded) {
    googleScriptLoaded = true;
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client";
    s.async = true;
    s.defer = true;
    s.onload = renderBtn;
    document.head.appendChild(s);
  } else {
    renderBtn();
  }
}

$("#auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#auth-feedback");
  const email = $("#auth-email").value.trim();
  const password = $("#auth-password").value;
  const nome = $("#auth-nome").value.trim();
  try {
    if (state.authMode === "register") {
      await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({ nome: nome || email.split("@")[0], email, password }),
      });
    } else {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
    }
    closeAuthModal();
    await refreshAuth();
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-logout").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  await refreshAuth();
  switchTab("chat");
});

function renderAuthState() {
  const loggedIn = Boolean(state.user);
  $("#user-logged-out").classList.toggle("hidden", loggedIn);
  $("#user-logged-in").classList.toggle("hidden", !loggedIn);
  $("#account-guest-banner").classList.toggle("hidden", loggedIn);
  $("#account-content").classList.toggle("hidden", !loggedIn);

  const isAdmin = state.user?.role === "admin" || !state.requireAuth;
  $("#nav-admin-btn").classList.toggle("hidden", !isAdmin);

  if (!loggedIn) return;
  $("#lbl-user-name").textContent = state.user.nome;
  $("#lbl-user-email").textContent = state.user.email;
  $("#lbl-user-plan").textContent = String(state.user.plan_tier || "free").toUpperCase();

  const q = state.quota;
  if (q) {
    if (q.limit == null) {
      $("#lbl-quota-text").textContent = `${q.plan_nome}: ${q.used} consultas (ilimitado)`;
      $("#quota-fill").style.width = "100%";
    } else {
      const pct = Math.min(100, Math.round((q.used / Math.max(q.limit, 1)) * 100));
      $("#lbl-quota-text").textContent = `${q.used}/${q.limit} consultas no ${q.window === "dia" ? "dia" : "mês"}`;
      $("#quota-fill").style.width = `${pct}%`;
    }
  }
}

async function refreshAuth() {
  try {
    const me = await api("/api/auth/me");
    state.user = me.user;
    state.quota = me.quota;
    state.requireAuth = me.require_auth;
    state.googleClientId = me.google_client_id || "";
    renderAuthState();
  } catch {
    state.user = null;
    renderAuthState();
  }
}

/* === TAXONOMIA CROMÁTICA DO GRAFO === */
function getCatColor(catId) {
  const found = state.taxonomy.categories.find((c) => c.id === catId);
  if (found) return state.theme === "dark" ? found.dark : found.light;
  return state.theme === "dark" ? "#34D399" : "#2F6F65";
}

function getRelStyle(relId) {
  const found = state.taxonomy.relations.find((r) => r.id === relId);
  if (found) {
    return {
      color: state.theme === "dark" ? found.dark : found.light,
      dash: found.dash || "",
      width: found.width || 1.8,
      label: found.label,
    };
  }
  return {
    color: state.theme === "dark" ? "#64748B" : "#94A3B8",
    dash: "",
    width: 1.8,
    label: relId,
  };
}

async function loadTaxonomy() {
  try {
    const tax = await api("/api/graph/taxonomy");
    state.taxonomy = tax;
    state.activeCategories = new Set(tax.categories.map((c) => c.id));
    state.activeRelations = new Set(tax.relations.map((r) => r.id));
    renderGraphFilters();
  } catch {
    // fallback silencioso
  }
}

function renderGraphFilters() {
  const catEl = $("#graph-cat-filters");
  const relEl = $("#graph-rel-filters");
  if (!catEl || !relEl) return;

  catEl.innerHTML = state.taxonomy.categories
    .map((c) => {
      const col = state.theme === "dark" ? c.dark : c.light;
      const checked = state.activeCategories.has(c.id) ? "checked" : "";
      return `
        <label class="filter-chip">
          <input type="checkbox" data-cat-filter="${esc(c.id)}" ${checked} />
          <i class="sw" style="background:${col}"></i>
          <span>${esc(c.label)}</span>
        </label>`;
    })
    .join("");

  relEl.innerHTML = state.taxonomy.relations
    .map((r) => {
      const col = state.theme === "dark" ? r.dark : r.light;
      const checked = state.activeRelations.has(r.id) ? "checked" : "";
      return `
        <label class="filter-chip">
          <input type="checkbox" data-rel-filter="${esc(r.id)}" ${checked} />
          <i class="sw" style="background:${col};border-radius:2px;width:14px;height:3px;"></i>
          <span>${esc(r.id)}</span>
        </label>`;
    })
    .join("");

  $$("input[data-cat-filter]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = cb.dataset.catFilter;
      if (cb.checked) state.activeCategories.add(id);
      else state.activeCategories.delete(id);
      if (state.lastGraphData) renderSvgGraph(state.lastGraphData.nodes, state.lastGraphData.edges);
    });
  });

  $$("input[data-rel-filter]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = cb.dataset.relFilter;
      if (cb.checked) state.activeRelations.add(id);
      else state.activeRelations.delete(id);
      if (state.lastGraphData) renderSvgGraph(state.lastGraphData.nodes, state.lastGraphData.edges);
    });
  });
}

/* === STATUS, EDIÇÕES E CATÁLOGO === */
async function refreshHealthAndEditions() {
  try {
    const health = await api("/api/health");
    $("#dot-store").className = `dot ${health.store_connected ? "ok" : "err"}`;
    $("#lbl-store").textContent = health.store_connected
      ? `${health.storage_backend.toUpperCase()} (${health.edicoes_count} ed.)`
      : `Erro ${health.storage_backend}`;

    $("#dot-gemini").className = `dot ${health.gemini_configured ? "ok" : "warn"}`;
    $("#lbl-gemini").textContent = health.gemini_configured
      ? `IA: ${health.gemini_model}`
      : "Gemini não configurada";

    state.editions = health.edicoes || [];
    populateEditionSelects();
  } catch (err) {
    $("#lbl-store").textContent = `Offline: ${err.message}`;
  }
}

function populateEditionSelects() {
  const globalSel = $("#global-edition");
  const diffA = $("#diff-ed-a");
  const diffB = $("#diff-ed-b");

  const opts = ['<option value="live">Mais recente (live)</option>'];
  const diffOpts = [];
  for (const ed of state.editions) {
    opts.push(
      `<option value="${esc(ed.id_edicao)}">${esc(ed.id_edicao)} (${ed.total_dispositivos} disp.)</option>`
    );
    diffOpts.push(`<option value="${esc(ed.id_edicao)}">${esc(ed.id_edicao)}</option>`);
  }
  globalSel.innerHTML = opts.join("");
  globalSel.value = state.activeEdition;
  diffA.innerHTML = diffOpts.join("") || '<option value="v2026.2">v2026.2</option>';
  diffB.innerHTML = diffOpts.join("") || '<option value="v2027.1-fev">v2027.1-fev</option>';
  if (state.editions.length >= 2) {
    diffA.value = state.editions[state.editions.length - 1].id_edicao;
    diffB.value = state.editions[0].id_edicao;
  }
}

$("#global-edition").addEventListener("change", (e) => {
  state.activeEdition = e.target.value;
});

async function loadCatalog() {
  const data = await api("/api/catalog");
  state.catalog = data.normas || [];
  const normOpts = state.catalog
    .map((n) => `<option value="${esc(n.codigo)}">${esc(n.codigo)} — ${esc(n.nome)}</option>`)
    .join("");
  $("#search-norma").innerHTML = '<option value="">Todas as normas</option>' + normOpts;
  if ($("#up-norma-codigo")) {
    $("#up-norma-codigo").innerHTML = normOpts;
    $("#up-norma-codigo").value = "LC214";
  }

  const defaults = new Set(["CF88", "CTN", "EC132", "LC214", "LC227"]);
  $("#catalog-checkboxes").innerHTML = state.catalog
    .map(
      (n) => `
      <label class="cat-item">
        <input type="checkbox" name="ingest_code" value="${esc(n.codigo)}" data-cat="${esc(n.categoria)}" ${
        defaults.has(n.codigo) ? "checked" : ""
      } />
        <span><strong>${esc(n.codigo)}</strong> (${esc(n.categoria)})</span>
      </label>`
    )
    .join("");
}

/* === TAB 1: CHAT AGENTE GRAPHRAG === */
function appendChatMessage(role, htmlBody, meta, tags = []) {
  const feed = $("#chat-feed");
  const div = document.createElement("div");
  div.className = `chat-msg ${role}`;
  const tagsHtml = tags.length
    ? `<div class="msg-tags">${tags
        .map((t) => `<span class="pill ${t.warn ? "warn" : ""}">${esc(t.text)}</span>`)
        .join("")}</div>`
    : "";
  div.innerHTML = `<div class="msg-meta">${esc(meta)}</div><div class="msg-body">${htmlBody}</div>${tagsHtml}`;
  feed.appendChild(div);
  feed.scrollTop = feed.scrollHeight;
  return div;
}

function renderInlineMarkdown(raw) {
  let s = esc(raw);
  s = s.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a class="md-link" href="$2" target="_blank" rel="noopener noreferrer">$1 ↗</a>'
  );
  s = s.replace(
    /\[([^\]|]+)\s*\|\s*(urn:lex:[^\]]+)\]/gi,
    (_, lbl, urn) =>
      `<button type="button" class="cite-chip" onclick="openInGraph('${urn}')">${lbl.trim()}</button>`
  );
  s = s.replace(
    /(^|[\s(>])(https?:\/\/[^\s<)]+)/g,
    '$1<a class="md-link" href="$2" target="_blank" rel="noopener noreferrer">$2 ↗</a>'
  );
  s = s.replace(/`([^`]+)`/g, '<code class="md-code">$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/__([^_]+)__/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  return s;
}

function renderMarkdown(text) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let inUl = false;
  let inOl = false;
  let inQuote = false;
  let tableRows = [];

  const closeLists = () => {
    if (inUl) { out.push("</ul>"); inUl = false; }
    if (inOl) { out.push("</ol>"); inOl = false; }
  };
  const closeQuote = () => {
    if (inQuote) { out.push("</blockquote>"); inQuote = false; }
  };
  const flushTable = () => {
    if (!tableRows.length) return;
    const rows = tableRows.filter((r) => !/^\s*\|?[\s:\-|]+\|?\s*$/.test(r));
    if (rows.length) {
      out.push('<div class="md-table-wrap"><table class="md-table">');
      rows.forEach((row, idx) => {
        const cells = row.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const tag = idx === 0 ? "th" : "td";
        out.push(`<tr>${cells.map((c) => `<${tag}>${renderInlineMarkdown(c)}</${tag}>`).join("")}</tr>`);
      });
      out.push("</table></div>");
    }
    tableRows = [];
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (/^\|.+\|$/.test(line)) { closeLists(); closeQuote(); tableRows.push(line); continue; }
    flushTable();
    if (!line) { closeLists(); closeQuote(); continue; }
    if (/^([-*_]){3,}$/.test(line)) { closeLists(); closeQuote(); out.push('<hr class="md-hr" />'); continue; }
    const mHead = line.match(/^(#{1,4})\s+(.+)$/);
    if (mHead) {
      closeLists(); closeQuote();
      const lvl = Math.min(mHead[1].length + 1, 5);
      out.push(`<h${lvl} class="md-h md-h${mHead[1].length}">${renderInlineMarkdown(mHead[2])}</h${lvl}>`);
      continue;
    }
    const mQuote = line.match(/^>\s?(.*)$/);
    if (mQuote) {
      closeLists();
      if (!inQuote) { out.push('<blockquote class="md-quote">'); inQuote = true; }
      out.push(`<p>${renderInlineMarkdown(mQuote[1])}</p>`);
      continue;
    }
    closeQuote();
    const mUl = line.match(/^[-*•]\s+(.+)$/);
    if (mUl) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push('<ul class="md-list">'); inUl = true; }
      out.push(`<li>${renderInlineMarkdown(mUl[1])}</li>`);
      continue;
    }
    const mOl = line.match(/^\d+\.\s+(.+)$/);
    if (mOl) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push('<ol class="md-list">'); inOl = true; }
      out.push(`<li>${renderInlineMarkdown(mOl[1])}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p class="md-p">${renderInlineMarkdown(line)}</p>`);
  }
  flushTable(); closeLists(); closeQuote();
  return out.join("");
}

function renderSourcesSection(fontes) {
  if (!fontes || !fontes.length) return "";
  const cards = fontes
    .map((f) => {
      const isSumula = f.tipo === "sumula";
      const tipoBadge = isSumula
        ? '<span class="src-badge sumula">Súmula</span>'
        : f.tipo === "legislacao_conectada"
          ? '<span class="src-badge linked">Norma Conectada</span>'
          : '<span class="src-badge law">Legislação</span>';
      const links = [];
      if (f.url_oficial) {
        links.push(
          `<a class="src-link" href="${esc(f.url_oficial)}" target="_blank" rel="noopener noreferrer">${
            isSumula ? "Portal Oficial ↗" : "Texto Oficial (Planalto) ↗"
          }</a>`
        );
      }
      if (f.url_lexml) {
        links.push(
          `<a class="src-link secondary" href="${esc(f.url_lexml)}" target="_blank" rel="noopener noreferrer">LexML URN ↗</a>`
        );
      }
      const dispChips = (f.dispositivos || [])
        .slice(0, 6)
        .map(
          (d) =>
            `<button type="button" class="cite-chip ${
              d.status === "REVOGADO" ? "rev" : ""
            }" onclick="openInGraph('${esc(d.urn_fragmento)}')">${esc(d.rotulo)}</button>`
        )
        .join("");
      return `
        <div class="source-card">
          <div class="source-head">
            <div>${tipoBadge}<strong>${esc(f.codigo)}</strong> — ${esc(f.nome)}</div>
            <div class="source-links">${links.join("")}</div>
          </div>
          ${dispChips ? `<div class="source-chips">${dispChips}</div>` : ""}
          ${f.enunciado ? `<div class="source-snippet">${esc(f.enunciado)}</div>` : ""}
        </div>`;
    })
    .join("");
  return `<div class="agent-section"><div class="agent-section-title">📚 Fontes Oficiais e Links Diretos</div><div class="sources-grid">${cards}</div></div>`;
}

/* === MOTOR SVG DIRECIONADO (BORDAS EXATAS + SETINHAS + CURVAS BÉZIER + CORES POR CATEGORIA) === */
function buildDirectedGraphSvgMarkup({
  nodes,
  edges,
  width,
  height,
  markerPrefix,
  interactiveClick = true,
}) {
  if (!nodes.length) {
    return `<text x="${width / 2}" y="${height / 2}" fill="#64748b" text-anchor="middle">Nenhum nó visível com os filtros atuais.</text>`;
  }

  const textColor = state.theme === "dark" ? "#e8eff7" : "#1e293b";
  const pillBg = state.theme === "dark" ? "#0f1622" : "#ffffff";
  const cx = width / 2;
  const cy = height / 2;

  // Layout limpo: se há 1 centro, posiciona no centro + anel externo espaçado;
  // se há vários nós (minigrafo multi-artigo), organiza em anel elíptico amplo sem sobrepor!
  const pos = new Map();
  const radiusMap = new Map();
  const centers = nodes.filter((n) => n.group === "center");
  const others = nodes.filter((n) => n.group !== "center");

  nodes.forEach((n) => {
    radiusMap.set(n.id, n.group === "center" ? 24 : 19);
  });

  if (centers.length === 1 && others.length > 0) {
    pos.set(centers[0].id, { x: cx, y: cy });
    const rx = Math.min(width * 0.36, 280);
    const ry = Math.min(height * 0.36, 175);
    others.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / others.length - Math.PI / 2;
      pos.set(n.id, { x: cx + rx * Math.cos(angle), y: cy + ry * Math.sin(angle) });
    });
  } else {
    // Distribui todos em elipse espaçada (centros em destaque na parte superior/esquerda, alvos opostos)
    const ordered = [...centers, ...others];
    const rx = Math.min(width * 0.39, 310);
    const ry = Math.min(height * 0.35, 130);
    ordered.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / Math.max(ordered.length, 1) - Math.PI / 2;
      pos.set(n.id, { x: cx + rx * Math.cos(angle), y: cy + ry * Math.sin(angle) });
    });
  }

  // Coleta cores únicas de arestas para criar <marker> de setinhas direcionais
  const markerDefs = new Map();
  edges.forEach((e) => {
    const rs = getRelStyle(e.label);
    const safeId = `${markerPrefix}-${e.label.replace(/[^a-zA-Z0-9]/g, "")}`;
    if (!markerDefs.has(safeId)) {
      markerDefs.set(
        safeId,
        `<marker id="${safeId}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 1.5 L 9.5 5 L 0 8.5 z" fill="${rs.color}" />
        </marker>`
      );
    }
  });
  const defsSvg = `<defs>${Array.from(markerDefs.values()).join("")}</defs>`;

  // Desenha arestas saindo EXATAMENTE da borda do círculo origem até a borda do destino com curva suave + seta
  const pairCounts = new Map();
  const edgePaths = [];
  const edgeLabels = [];

  edges
    .filter((e) => pos.has(e.source) && pos.has(e.target) && e.source !== e.target)
    .forEach((e, idx) => {
      const a = pos.get(e.source);
      const b = pos.get(e.target);
      const rA = radiusMap.get(e.source) || 20;
      const rB = radiusMap.get(e.target) || 20;
      const rs = getRelStyle(e.label);
      const safeId = `${markerPrefix}-${e.label.replace(/[^a-zA-Z0-9]/g, "")}`;

      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.hypot(dx, dy) || 1;
      const ux = dx / dist;
      const uy = dy / dist;

      // Normal perpendicular para arco suave (evita cruzar sobre outros nós e desempata arestas duplas)
      const pairKey = [e.source, e.target].sort().join("|");
      const seen = pairCounts.get(pairKey) || 0;
      pairCounts.set(pairKey, seen + 1);
      const sign = seen % 2 === 0 ? 1 : -1;
      const curveMag = Math.min(34, dist * 0.14) * (1 + seen * 0.65) * sign;

      const midX = (a.x + b.x) / 2;
      const midY = (a.y + b.y) / 2;
      const ctrlX = midX - uy * curveMag;
      const ctrlY = midY + ux * curveMag;

      // Tangentes nas extremidades da curva quadrática para ancorar exatamente na borda dos círculos
      const tStartDx = ctrlX - a.x;
      const tStartDy = ctrlY - a.y;
      const tStartLen = Math.hypot(tStartDx, tStartDy) || 1;
      const startX = a.x + (tStartDx / tStartLen) * (rA + 2);
      const startY = a.y + (tStartDy / tStartLen) * (rA + 2);

      const tEndDx = b.x - ctrlX;
      const tEndDy = b.y - ctrlY;
      const tEndLen = Math.hypot(tEndDx, tEndDy) || 1;
      const endX = b.x - (tEndDx / tEndLen) * (rB + 5);
      const endY = b.y - (tEndDy / tEndLen) * (rB + 5);

      // Ponto médio real na curva Bézier (t = 0.5) para posicionar o selo da relação
      const lblX = 0.25 * startX + 0.5 * ctrlX + 0.25 * endX;
      const lblY = 0.25 * startY + 0.5 * ctrlY + 0.25 * endY;

      edgePaths.push(
        `<path d="M ${startX.toFixed(1)} ${startY.toFixed(1)} Q ${ctrlX.toFixed(1)} ${ctrlY.toFixed(
          1
        )} ${endX.toFixed(1)} ${endY.toFixed(1)}" fill="none" stroke="${rs.color}" stroke-width="${
          rs.width
        }" ${rs.dash ? `stroke-dasharray="${rs.dash}"` : ""} marker-end="url(#${safeId})" opacity="0.9" />`
      );

      const lblW = Math.max(54, e.label.length * 5.8 + 12);
      edgeLabels.push(
        `<g pointer-events="none" data-edge="${idx}">
          <rect x="${(lblX - lblW / 2).toFixed(1)}" y="${(lblY - 8).toFixed(1)}" width="${lblW.toFixed(
          1
        )}" height="15" rx="4" fill="${pillBg}" stroke="${rs.color}" stroke-width="0.9" stroke-opacity="0.65" />
          <text x="${lblX.toFixed(1)}" y="${(lblY + 2.5).toFixed(1)}" fill="${rs.color}" font-size="8" font-weight="700" text-anchor="middle">${esc(
          e.label
        )}</text>
        </g>`
      );
    });

  // Desenha nós coloridos por categoria com sigla dentro da forma e rótulo legível abaixo
  const nodeSvg = nodes
    .map((n) => {
      const p = pos.get(n.id);
      const r = radiusMap.get(n.id) || 20;
      const color = getCatColor(n.category || "constitucional");
      const isCenter = n.group === "center";
      const isRev = n.status === "REVOGADO" || n.status === "VETADO";
      const isSum = n.category === "sumula";
      const canOpen = interactiveClick && n.id.includes("!");
      const clickAttr = canOpen ? `onclick="openInGraph('${esc(n.id)}')"` : "";

      const shortCode = (n.norma_codigo || n.label.split(/\s+/)[0] || "LEI").slice(0, 6).toUpperCase();
      const fillColor = isCenter ? color : color;
      const fillOp = isCenter ? "0.92" : state.theme === "dark" ? "0.28" : "0.18";
      const innerTxtColor = isCenter ? "#ffffff" : color;

      const shape = isSum
        ? `<polygon points="${p.x},${p.y - r} ${p.x + r},${p.y} ${p.x},${p.y + r} ${p.x - r},${p.y}" fill="${fillColor}" fill-opacity="${fillOp}" stroke="${color}" stroke-width="2.4" />`
        : `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}" fill="${fillColor}" fill-opacity="${fillOp}" stroke="${
            isRev ? "#dc2626" : color
          }" stroke-width="${isCenter ? "2.8" : "2.2"}" ${isRev ? 'stroke-dasharray="4 3"' : ""} />`;

      const outerHalo = isCenter
        ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r + 4}" fill="none" stroke="${color}" stroke-opacity="0.32" stroke-width="1.5" />`
        : "";

      return `
        <g class="g-node" data-id="${esc(n.id)}" style="cursor:${canOpen ? "pointer" : "default"}" ${clickAttr}>
          <title>${esc(n.label)} [${esc(n.category || "")}] — ${esc(n.snippet || n.id)}</title>
          ${outerHalo}
          ${shape}
          <text x="${p.x.toFixed(1)}" y="${(p.y + 3.5).toFixed(1)}" fill="${innerTxtColor}" font-size="${
        isCenter ? "9.5" : "8.5"
      }" font-weight="800" text-anchor="middle">${esc(shortCode)}</text>
          <text x="${p.x.toFixed(1)}" y="${(p.y + r + 14).toFixed(1)}" fill="${textColor}" font-size="10.5" font-weight="700" text-anchor="middle">${esc(
        n.label.slice(0, 24)
      )}</text>
        </g>`;
    })
    .join("");

  return defsSvg + edgePaths.join("") + nodeSvg + edgeLabels.join("");
}

function renderInlineGraphSection(grafo) {
  const nodes = grafo?.nodes || [];
  const edges = grafo?.edges || [];
  const leiLinks = grafo?.conexoes_entre_leis || [];
  const resumo = grafo?.resumo_relacoes || [];
  if (!nodes.length && !leiLinks.length) return "";

  const macroHtml = leiLinks.length
    ? `<div class="law-rel-strip">${leiLinks
        .map(
          (r) =>
            `<span class="law-rel-chip"><strong>${esc(r.origem)}</strong> <span class="rel-arrow">──[${esc(
              r.relacao
            )}]──▶</span> <strong>${esc(r.destino)}</strong></span>`
        )
        .join("")}</div>`
    : "";

  const centers = nodes.filter((n) => n.group === "center").slice(0, 5);
  const others = nodes.filter((n) => !centers.includes(n)).slice(0, 7);
  const shownNodes = [...centers, ...others];

  // Legenda compacta apenas das categorias presentes neste minigrafo
  const usedCats = Array.from(new Set(shownNodes.map((n) => n.category || "constitucional")));
  const legendHtml = usedCats
    .map((cid) => {
      const found = state.taxonomy.categories.find((c) => c.id === cid);
      const col = getCatColor(cid);
      const lbl = found ? found.label : cid;
      return `<span class="inline-leg-item"><i class="sw" style="background:${col}"></i>${esc(lbl)}</span>`;
    })
    .join("");

  const width = 760;
  const height = 340;
  const markerPrefix = `mg${Math.random().toString(36).slice(2, 7)}`;
  const svgMarkup = buildDirectedGraphSvgMarkup({
    nodes: shownNodes,
    edges,
    width,
    height,
    markerPrefix,
    interactiveClick: true,
  });

  const listHtml = resumo.length
    ? `<ul class="rel-list">${resumo
        .slice(0, 8)
        .map((r) => `<li><strong>${esc(r.origem)}</strong> <code>${esc(r.relacao)}</code> <strong>${esc(r.destino)}</strong></li>`)
        .join("")}</ul>`
    : '<p class="muted">Clique em qualquer artigo citado acima para expandir suas remissões no Explorador de Grafo.</p>';

  return `
    <div class="agent-section">
      <div class="agent-section-title">🕸️ Perspectiva do Grafo de Conhecimento (Categorias &amp; Relações entre Leis)</div>
      ${macroHtml}
      ${legendHtml ? `<div class="inline-legend">${legendHtml}</div>` : ""}
      ${shownNodes.length > 1 ? `<svg class="inline-graph-svg" viewBox="0 0 ${width} ${height}">${svgMarkup}</svg>` : ""}
      ${listHtml}
    </div>`;
}

$$(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    $("#chat-input").value = chip.dataset.prompt;
    $("#chat-form").requestSubmit();
  });
});

$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const pergunta = input.value.trim();
  if (!pergunta) return;

  if (state.requireAuth && !state.user) {
    window.openAuthModal("register");
    return;
  }

  appendChatMessage("user", esc(pergunta), `Você • Edição ${state.activeEdition}`);
  input.value = "";
  const btn = $("#chat-submit");
  btn.disabled = true;
  const loadingMsg = appendChatMessage("assistant", "Consultando grafo de conhecimento e Gemini API...", "Vade Mecum Pro • Pesquisando");

  try {
    const resp = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ pergunta, edicao: state.activeEdition }),
    });
    if (resp.quota) {
      state.quota = resp.quota;
      renderAuthState();
    }
    const tags = [];
    if (resp.edicoes_consultadas?.length) tags.push({ text: `Edição: ${resp.edicoes_consultadas.join(", ")}` });
    tags.push({ text: `${resp.tool_calls_used?.length || 0} ferramentas` });
    tags.push({ text: `${resp.fontes?.length || 0} fonte(s)` });
    if (resp.alertas_vigencia?.length) tags.push({ text: `${resp.alertas_vigencia.length} alerta(s)`, warn: true });
    loadingMsg.remove();
    const formattedHtml =
      `<div class="md-content">${renderMarkdown(resp.answer)}</div>` +
      renderSourcesSection(resp.fontes) +
      renderInlineGraphSection(resp.grafo_conexoes);
    appendChatMessage("assistant", formattedHtml, "Vade Mecum Pro • Resposta Verificada", tags);
  } catch (err) {
    loadingMsg.remove();
    if (err.status === 401) {
      window.openAuthModal("login");
      appendChatMessage("assistant", esc(err.message), "Autenticação necessária");
    } else if (err.status === 402) {
      appendChatMessage(
        "assistant",
        `<p>${esc(err.message)}</p><button type="button" class="btn btn-primary btn-sm" onclick="switchTabFromInline('account')">Fazer Upgrade (PRO R$ 20 / Premium R$ 50) →</button>`,
        "Limite do Plano Atingido"
      );
    } else {
      appendChatMessage("assistant", `<span style="color:var(--err)">${esc(err.message)}</span>`, "Erro");
    }
  } finally {
    btn.disabled = false;
  }
});

window.switchTabFromInline = (tab) => switchTab(tab);

/* === TAB 2: BUSCA HÍBRIDA === */
$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const query = $("#search-query").value.trim();
  const norma_codigo = $("#search-norma").value || null;
  const incluir_revogados = $("#search-revoked").checked;
  const resultsEl = $("#search-results");
  const metaEl = $("#search-meta");
  resultsEl.innerHTML = '<p class="muted">Executando busca híbrida...</p>';
  metaEl.classList.add("hidden");

  try {
    const data = await api("/api/search", {
      method: "POST",
      body: JSON.stringify({ query, edicao: state.activeEdition, norma_codigo, incluir_revogados, top_k: 8 }),
    });
    metaEl.classList.remove("hidden");
    metaEl.innerHTML = `Intenção: <strong>${esc(data.intent)}</strong> • Pesos: Léxico <strong>${data.weights.lexical}</strong> / Semântico <strong>${data.weights.semantic}</strong> • Encontrados: <strong>${data.total}</strong>`;
    if (!data.hits.length) {
      resultsEl.innerHTML = '<p class="muted">Nenhum dispositivo encontrado.</p>';
      return;
    }
    resultsEl.innerHTML = data.hits
      .map((h) => {
        const isRev = h.status === "REVOGADO" || h.status === "VETADO";
        const remHtml = (h.remissoes || []).length
          ? h.remissoes.map((r) => `<div>• <strong>${esc(r.rotulo)}</strong></div>`).join("")
          : '<span class="muted">Nenhuma remissão direta</span>';
        const sumHtml = (h.sumulas || []).length
          ? h.sumulas.map((s) => `<div>• <strong>${esc(s.id_sumula)}</strong>: ${esc(s.enunciado)}</div>`).join("")
          : '<span class="muted">Nenhuma súmula vinculada</span>';
        return `
        <article class="hit-card">
          <div class="hit-head">
            <div>
              <div class="hit-title">${esc(h.norma_codigo)} — ${esc(h.rotulo)} <span class="badge ${isRev ? "rev" : "ok"}">${esc(h.status)}</span></div>
              <div class="hit-urn">${esc(h.urn_fragmento)}</div>
            </div>
            <div class="btn-group">
              <button class="btn btn-secondary btn-sm" onclick="openInGraph('${esc(h.urn_fragmento)}')">Ver no Grafo</button>
              <button class="btn btn-ghost btn-sm" onclick="openInDiff('${esc(h.urn_fragmento)}')">Diff Versões</button>
            </div>
          </div>
          <div>${esc(h.texto_integral)}</div>
          <div class="score-row">
            <span>Score: <strong>${h.score_final.toFixed(4)}</strong></span>
            <span>BM25: ${h.score_lexico.toFixed(4)}</span>
            <span>Semântico: ${h.score_semantico.toFixed(4)}</span>
            <span>Grafo: ${h.score_grafo.toFixed(4)}</span>
            <span>Edição: ${esc(h.edicao)}</span>
          </div>
          <div class="hit-extra">
            <div><strong>Remissões no Grafo</strong>${remHtml}</div>
            <div><strong>Súmulas Vinculadas</strong>${sumHtml}</div>
          </div>
        </article>`;
      })
      .join("");
  } catch (err) {
    resultsEl.innerHTML = `<div class="feedback err">${esc(err.message)}</div>`;
  }
});

/* === TAB 3: EXPLORADOR VISUAL DE GRAFO (CATEGORIAS + RELAÇÕES) === */
window.openInGraph = (urn) => {
  $("#graph-urn").value = urn;
  switchTab("graph");
  loadSubgraph(urn, Number($("#graph-depth").value || 1));
};

window.openInDiff = (urn) => {
  $("#diff-urn").value = urn;
  switchTab("diff");
  $("#diff-form").requestSubmit();
};

$("#graph-form").addEventListener("submit", (e) => {
  e.preventDefault();
  loadSubgraph($("#graph-urn").value.trim(), Number($("#graph-depth").value || 1));
});

async function loadSubgraph(urn, depth = 1) {
  const svg = $("#graph-svg");
  svg.innerHTML = '<text x="410" y="250" fill="#64748b" text-anchor="middle">Carregando subgrafo...</text>';
  try {
    const data = await api(
      `/api/graph/subgraph?urn=${encodeURIComponent(urn)}&edicao=${encodeURIComponent(state.activeEdition)}&depth=${depth}`
    );
    state.lastGraphData = data;
    renderSvgGraph(data.nodes, data.edges);
    const center = data.nodes.find((n) => n.group === "center") || data.nodes[0];
    if (center) renderInspector(center);
  } catch (err) {
    svg.innerHTML = `<text x="410" y="250" fill="#c53030" text-anchor="middle">${esc(err.message)}</text>`;
  }
}

function renderInspector(node) {
  const canCenter = node.id.includes("!");
  const catColor = getCatColor(node.category || "constitucional");
  $("#graph-inspector").innerHTML = `
    <h3>${esc(node.label)}</h3>
    <div style="display:flex;gap:6px;flex-wrap:wrap;">
      <span class="badge" style="border-color:${catColor};color:${catColor};">${esc(node.category || "geral")}</span>
      <span class="badge ${node.status === "REVOGADO" ? "rev" : "ok"}">${esc(node.status)}</span>
    </div>
    <div class="hit-urn">${esc(node.id)}</div>
    <p>${esc(node.snippet || "(Sem trecho disponível)")}</p>
    ${canCenter ? `<button class="btn btn-secondary btn-sm" onclick="openInGraph('${esc(node.id)}')">Centralizar Grafo Neste Nó</button>` : ""}
  `;
}

function renderSvgGraph(nodes, edges) {
  const svg = $("#graph-svg");
  const filteredNodes = nodes.filter(
    (n) => n.group === "center" || !state.activeCategories.size || state.activeCategories.has(n.category || "constitucional")
  );
  const visibleIds = new Set(filteredNodes.map((n) => n.id));
  const filteredEdges = edges.filter(
    (e) =>
      visibleIds.has(e.source) &&
      visibleIds.has(e.target) &&
      (!state.activeRelations.size || state.activeRelations.has(e.label))
  );

  svg.innerHTML = buildDirectedGraphSvgMarkup({
    nodes: filteredNodes,
    edges: filteredEdges,
    width: 820,
    height: 500,
    markerPrefix: "exp",
    interactiveClick: false,
  });

  const byId = new Map(filteredNodes.map((n) => [n.id, n]));
  $$("#graph-svg .g-node").forEach((g) => {
    g.style.cursor = "pointer";
    g.addEventListener("click", () => {
      const node = byId.get(g.dataset.id);
      if (node) renderInspector(node);
    });
  });
}

/* === TAB 4: DIFF === */
$("#diff-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = $("#diff-output");
  out.innerHTML = '<p class="muted">Comparando versões...</p>';
  try {
    const res = await api("/api/diff", {
      method: "POST",
      body: JSON.stringify({
        urn_fragmento: $("#diff-urn").value.trim(),
        edicao_a: $("#diff-ed-a").value,
        edicao_b: $("#diff-ed-b").value,
      }),
    });
    const va = res.versao_a;
    const vb = res.versao_b;
    out.innerHTML = `
      <div class="meta-strip">Status: <strong>${res.alterado ? "HOUVE ALTERAÇÃO" : "SEM ALTERAÇÃO"}</strong> • <code>${esc(res.urn_fragmento)}</code></div>
      <div class="diff-cols">
        <div class="card"><h3>Edição ${esc(res.edicao_a)} <span class="badge">${esc(va?.status || "AUSENTE")}</span></h3><p>${esc(va?.texto_integral || "(Inexistente)")}</p></div>
        <div class="card"><h3>Edição ${esc(res.edicao_b)} <span class="badge">${esc(vb?.status || "AUSENTE")}</span></h3><p>${esc(vb?.texto_integral || "(Inexistente)")}</p></div>
      </div>
      <div class="diff-pre">${esc(res.diff_unificado || "(Textos idênticos)")}</div>`;
  } catch (err) {
    out.innerHTML = `<div class="feedback err">${esc(err.message)}</div>`;
  }
});

/* === TAB 5: CONTA, CHECKOUT ASAAS & HISTÓRICO === */
window.startCheckout = async function startCheckout(planTier) {
  const fb = $("#checkout-feedback");
  if (!state.user) {
    window.openAuthModal("register");
    return;
  }
  setFeedback(fb, `Gerando assinatura mensal ${planTier.toUpperCase()} no Asaas...`, true);
  try {
    const res = await api("/api/billing/checkout", {
      method: "POST",
      body: JSON.stringify({
        plan_tier: planTier,
        cpf_cnpj: $("#checkout-cpf").value.trim(),
        billing_type: $("#checkout-billing").value,
      }),
    });
    if (res.invoice_url) {
      fb.classList.remove("hidden", "err");
      fb.classList.add("ok");
      fb.innerHTML = `Assinatura criada no Asaas (R$ ${res.value.toFixed(2)}/mês)! <a class="md-link" href="${esc(
        res.invoice_url
      )}" target="_blank" rel="noopener noreferrer">Abrir fatura Pix / Cartão ↗</a>`;
      window.open(res.invoice_url, "_blank", "noopener,noreferrer");
    } else {
      setFeedback(fb, `Assinatura ${res.subscription_id} criada com sucesso! Aguarde confirmação do pagamento.`, true);
    }
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
};

async function loadUserChats() {
  const box = $("#user-chat-history");
  if (!state.user) return;
  try {
    const data = await api("/api/chats?limit=15");
    const chats = data.chats || [];
    if (!chats.length) {
      box.innerHTML = '<p class="muted">Nenhuma consulta salva ainda.</p>';
      return;
    }
    box.innerHTML = chats
      .map(
        (c) => `
      <div class="history-item">
        <div>
          <strong>${esc(c.pergunta)}</strong>
          <div class="hint">Edição ${esc(c.edicao)} • ${new Date(c.created_at).toLocaleString("pt-BR")}</div>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" onclick="reuseHistoryPrompt('${esc(c.pergunta).replaceAll("'", "\\'")}')">Reabrir</button>
      </div>`
      )
      .join("");
  } catch {
    box.innerHTML = '<p class="muted">Não foi possível carregar o histórico.</p>';
  }
}

window.reuseHistoryPrompt = (q) => {
  $("#chat-input").value = q;
  switchTab("chat");
};
$("#btn-refresh-chats")?.addEventListener("click", loadUserChats);

/* === TAB 6: PAINEL ADMINISTRATIVO === */
function setFeedback(el, text, ok = true) {
  el.classList.remove("hidden", "ok", "err");
  el.classList.add(ok ? "ok" : "err");
  el.textContent = text;
}

async function loadAdminConfig() {
  try {
    const cfg = await api("/api/admin/config");
    $("#cfg-backend").value = cfg.storage_backend;
    $("#cfg-gemini-model").value = cfg.gemini_model;
    $("#cfg-emb-dim").value = String(cfg.gemini_embedding_dim);
    $("#cfg-neo4j-uri").value = cfg.neo4j_uri;
    $("#cfg-neo4j-user").value = cfg.neo4j_user;
    $("#cfg-neo4j-db").value = cfg.neo4j_database;
    $("#cfg-google-client-id").value = cfg.google_client_id || "";
    $("#cfg-asaas-env").value = cfg.asaas_env || "sandbox";
    $("#cfg-public-url").value = cfg.public_base_url || "https://vade-mecum.pro";
    $("#cfg-gemini-key").value = "";
    $("#cfg-neo4j-pass").value = "";
    $("#cfg-asaas-key").value = "";
    $("#cfg-asaas-webhook").value = "";

    const badge = $("#cfg-key-badge");
    badge.className = `badge ${cfg.gemini_api_key_configured ? "ok" : "rev"}`;
    badge.textContent = cfg.gemini_api_key_configured ? "Configurada" : "Não configurada";
    $("#cfg-key-masked").textContent = cfg.gemini_api_key_configured
      ? `Chave salva: ${cfg.gemini_api_key_masked}`
      : "Nenhuma chave Gemini salva ainda.";

    const aBadge = $("#cfg-asaas-badge");
    aBadge.className = `badge ${cfg.asaas_api_key_configured ? "ok" : "rev"}`;
    aBadge.textContent = cfg.asaas_api_key_configured ? cfg.asaas_api_key_masked : "Não configurada";
  } catch {
    // usuário sem role admin
  }
}

async function loadAdminUsers() {
  const wrap = $("#admin-users-list");
  try {
    const data = await api("/api/admin/users");
    const users = data.users || [];
    if (!users.length) {
      wrap.innerHTML = '<p class="muted">Nenhum usuário cadastrado ainda.</p>';
      return;
    }
    wrap.innerHTML = `
      <table class="users-table">
        <thead><tr><th>Usuário</th><th>Plano</th><th>Papel</th><th>Mês</th></tr></thead>
        <tbody>
          ${users
            .map(
              (u) => `
            <tr>
              <td><strong>${esc(u.nome)}</strong><div class="hint">${esc(u.email)}</div></td>
              <td>
                <select class="select" style="padding:4px 6px;font-size:12px;" onchange="adminSetUser('${esc(u.id)}', {plan_tier: this.value})">
                  <option value="free" ${u.plan_tier === "free" ? "selected" : ""}>Free</option>
                  <option value="pro" ${u.plan_tier === "pro" ? "selected" : ""}>PRO</option>
                  <option value="premium" ${u.plan_tier === "premium" ? "selected" : ""}>Premium</option>
                </select>
              </td>
              <td>
                <select class="select" style="padding:4px 6px;font-size:12px;" onchange="adminSetUser('${esc(u.id)}', {role: this.value})">
                  <option value="user" ${u.role === "user" ? "selected" : ""}>user</option>
                  <option value="admin" ${u.role === "admin" ? "selected" : ""}>admin</option>
                </select>
              </td>
              <td>${u.consultas_mes || 0}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  } catch (err) {
    wrap.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

window.adminSetUser = async (uid, patch) => {
  const fb = $("#admin-users-feedback");
  try {
    await api(`/api/admin/users/${encodeURIComponent(uid)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    setFeedback(fb, "Usuário atualizado com sucesso.", true);
    await refreshAuth();
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
};
$("#btn-refresh-users")?.addEventListener("click", loadAdminUsers);

$("#btn-toggle-key").addEventListener("click", () => {
  const inp = $("#cfg-gemini-key");
  const isPwd = inp.type === "password";
  inp.type = isPwd ? "text" : "password";
  $("#btn-toggle-key").textContent = isPwd ? "Ocultar" : "Mostrar";
});

$("#admin-config-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#admin-config-feedback");
  try {
    const payload = {
      storage_backend: $("#cfg-backend").value,
      gemini_model: $("#cfg-gemini-model").value,
      gemini_embedding_dim: Number($("#cfg-emb-dim").value),
      neo4j_uri: $("#cfg-neo4j-uri").value.trim(),
      neo4j_user: $("#cfg-neo4j-user").value.trim(),
      neo4j_database: $("#cfg-neo4j-db").value.trim(),
      google_client_id: $("#cfg-google-client-id").value.trim(),
      asaas_env: $("#cfg-asaas-env").value,
      public_base_url: $("#cfg-public-url").value.trim(),
    };
    if ($("#cfg-gemini-key").value.trim()) payload.gemini_api_key = $("#cfg-gemini-key").value.trim();
    if ($("#cfg-neo4j-pass").value.trim()) payload.neo4j_password = $("#cfg-neo4j-pass").value.trim();
    if ($("#cfg-asaas-key").value.trim()) payload.asaas_api_key = $("#cfg-asaas-key").value.trim();
    if ($("#cfg-asaas-webhook").value.trim()) payload.asaas_webhook_token = $("#cfg-asaas-webhook").value.trim();

    await api("/api/admin/config", { method: "PUT", body: JSON.stringify(payload) });
    await Promise.all([loadAdminConfig(), refreshHealthAndEditions(), refreshAuth()]);
    setFeedback(fb, "Configurações salvas com segurança em .env (permissão 0600).", true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-test-conn").addEventListener("click", async () => {
  const fb = $("#admin-config-feedback");
  setFeedback(fb, "Testando conectividade com Neo4j e Gemini API...", true);
  try {
    const res = await api("/api/admin/test-connections", { method: "POST" });
    setFeedback(
      fb,
      `Grafo (${res.storage_backend}): ${res.neo4j.ok ? "OK" : "ERRO"} — ${res.neo4j.detail}\n` +
        `Gemini API: ${res.gemini.ok ? "OK" : "ERRO"} — ${res.gemini.detail}`,
      res.neo4j.ok && res.gemini.ok
    );
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-init-db").addEventListener("click", async () => {
  const fb = $("#admin-config-feedback");
  try {
    const res = await api("/api/admin/init-db", { method: "POST" });
    setFeedback(fb, `Schema inicializado em ${res.backend} (${res.embedding_dim}d).`, true);
    await refreshHealthAndEditions();
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error("Falha ao ler arquivo."));
    reader.readAsDataURL(file);
  });
}

$("#btn-load-demo").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  setFeedback(fb, "Carregando base demo (v2026.2 + v2027.1-fev)...", true);
  try {
    const res = await api("/api/admin/load-demo", { method: "POST" });
    await refreshHealthAndEditions();
    setFeedback(fb, `Base demo carregada (${res.backend})!`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-load-curated-sumulas").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  setFeedback(fb, "Carregando 35 Súmulas curadas...", true);
  try {
    const res = await api("/api/admin/load-curated-sumulas", { method: "POST" });
    setFeedback(fb, `${res.total_persistidas} súmulas (${res.vinculos_interpreta} vínculos INTERPRETA) gravadas!`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#upload-sumulas-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#sumulas-feedback");
  const file = $("#up-sum-file").files?.[0];
  const textVal = $("#up-sum-text").value.trim();
  if (!file && !textVal) { setFeedback(fb, "Selecione arquivo ou cole o texto.", false); return; }
  try {
    const payload = {
      tribunal: $("#up-sum-tribunal").value,
      vinculante: $("#up-sum-sv").checked,
      filename: file ? file.name : "colado.txt",
    };
    if (file) payload.content_base64 = await readFileAsBase64(file);
    else payload.content_text = textVal;
    const res = await api("/api/admin/upload-sumulas", { method: "POST", body: JSON.stringify(payload) });
    $("#up-sum-file").value = ""; $("#up-sum-text").value = "";
    setFeedback(fb, `${res.total_importadas} súmulas importadas (${res.vinculos_interpreta} vínculos INTERPRETA).`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-import-sumulas").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  try {
    const res = await api("/api/admin/import-sumulas", {
      method: "POST",
      body: JSON.stringify({ tribunal: "ALL", incluir_vinculantes: true, incluir_comuns: true, max_pages_stj: 5, fallback_seed: true }),
    });
    setFeedback(fb, `Total persistidas: ${res.total_persistidas}`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#upload-norma-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#upload-norma-feedback");
  const file = $("#up-norma-file").files?.[0];
  const textVal = $("#up-norma-text").value.trim();
  if (!file && !textVal) { setFeedback(fb, "Selecione arquivo ou cole o texto da norma.", false); return; }
  try {
    const payload = {
      codigo_norma: $("#up-norma-codigo").value,
      edicao: $("#up-norma-edicao").value.trim(),
      anterior: $("#up-norma-anterior").value.trim() || null,
      descricao: $("#up-norma-desc").value,
      filename: file ? file.name : "norma.txt",
      skip_embeddings: $("#up-norma-skip-emb").checked,
    };
    if (file) payload.content_base64 = await readFileAsBase64(file);
    else payload.content_text = textVal;
    const res = await api("/api/admin/upload-norma", { method: "POST", body: JSON.stringify(payload) });
    const r = res.report;
    await refreshHealthAndEditions();
    setFeedback(fb, `Norma ${res.norma} importada (${r.adicionados} novos, ${r.alterados} alterados, ${r.inalterados} inalterados).`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

/* === INGESTÃO EM LOTE COM PROGRESSO === */
let activeIngestJobId = null;
let ingestPollTimer = null;

$("#btn-select-tributario").addEventListener("click", () => {
  $$('input[name="ingest_code"]').forEach((cb) => {
    cb.checked = cb.value === "CF88" || cb.dataset.cat === "tributario" || cb.dataset.cat === "reforma_tributaria";
  });
});
$("#btn-select-all").addEventListener("click", () => {
  $$('input[name="ingest_code"]').forEach((cb) => (cb.checked = true));
});

function renderIngestJob(job) {
  const box = $("#ingest-progress-box");
  const fill = $("#prog-bar-fill");
  box.classList.remove("hidden");
  const pct = Math.min(100, Math.max(0, Number(job.percent || 0)));
  fill.style.width = `${pct}%`;
  fill.classList.remove("done", "err");
  if (job.status === "completed") fill.classList.add("done");
  if (job.status === "failed" || job.status === "cancelled") fill.classList.add("err");
  $("#prog-stage-label").textContent = `[${job.stage}] `;
  $("#prog-message").textContent = job.message || "";
  $("#prog-percent").textContent = `${pct.toFixed(0)}%`;
  const t = job.totals || {};
  $("#prog-totals").innerHTML = `<span>OK: <strong>${t.normas_ok || 0}/${(job.normas || []).length}</strong></span><span>Dispositivos: <strong>${t.total_processados || 0}</strong></span><span>Re-emb: <strong>${t.reembeddings_necessarios || 0}</strong></span>`;
  $("#prog-normas-pills").innerHTML = (job.normas || [])
    .map((n) => `<span class="norma-pill ${esc(n.status)}"><strong>${esc(n.codigo)}</strong>: ${esc(n.status)}</span>`)
    .join("");
  const logsEl = $("#prog-logs");
  logsEl.textContent = (job.logs || []).join("\n");
  logsEl.scrollTop = logsEl.scrollHeight;
  const isRunning = job.status === "running";
  $("#btn-run-ingest").disabled = isRunning;
  $("#btn-cancel-ingest").classList.toggle("hidden", !isRunning);
}

async function pollIngestJob(jobId) {
  const fb = $("#ingest-feedback");
  try {
    const job = await api(`/api/admin/ingest/jobs/${encodeURIComponent(jobId)}`);
    renderIngestJob(job);
    if (job.status === "running") {
      ingestPollTimer = setTimeout(() => pollIngestJob(jobId), 1200);
      return;
    }
    activeIngestJobId = null;
    await refreshHealthAndEditions();
    setFeedback(fb, `Status: ${job.status} (${job.totals?.normas_ok || 0} normas concluídas).`, job.status === "completed");
  } catch (err) {
    activeIngestJobId = null;
    $("#btn-run-ingest").disabled = false;
    setFeedback(fb, err.message, false);
  }
}

$("#btn-cancel-ingest").addEventListener("click", async () => {
  if (activeIngestJobId) await api(`/api/admin/ingest/jobs/${encodeURIComponent(activeIngestJobId)}/cancel`, { method: "POST" }).catch(() => {});
});

$("#admin-ingest-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#ingest-feedback");
  const codigos = $$('input[name="ingest_code"]:checked').map((cb) => cb.value);
  if (!codigos.length) { setFeedback(fb, "Selecione ao menos uma norma.", false); return; }
  fb.classList.add("hidden");
  if (ingestPollTimer) clearTimeout(ingestPollTimer);
  try {
    const job = await api("/api/admin/ingest/jobs", {
      method: "POST",
      body: JSON.stringify({
        edicao: $("#ing-edicao").value.trim(),
        anterior: $("#ing-anterior").value.trim() || null,
        descricao: $("#ing-desc").value.trim(),
        codigos,
        force_refresh: $("#ing-force").checked,
        skip_embeddings: $("#ing-skip-emb").checked,
      }),
    });
    activeIngestJobId = job.job_id;
    renderIngestJob(job);
    pollIngestJob(job.job_id);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

/* === BOOTSTRAP === */
(async function init() {
  await Promise.all([loadTaxonomy(), loadCatalog(), refreshHealthAndEditions(), refreshAuth()]);
  const params = new URLSearchParams(window.location.search);
  const authParam = params.get("auth");
  const planParam = params.get("plan");
  if (window.location.pathname.endsWith("/entrar") || authParam === "login") {
    if (!state.user) window.openAuthModal("login");
  } else if (window.location.pathname.endsWith("/cadastro") || authParam === "register") {
    if (!state.user) window.openAuthModal("register");
  }
  if (planParam && ["pro", "premium"].includes(planParam) && state.user) {
    switchTab("account");
  }
  if (window.location.pathname.endsWith("/admin") && (state.user?.role === "admin" || !state.requireAuth)) {
    switchTab("admin");
  }
})();
