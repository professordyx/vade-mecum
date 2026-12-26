/* Vade Mecum Legal GraphRAG — Frontend Interativo (compatível com raiz "/" e subcaminho "/vade-mecum/") */

const APP_BASE = (() => {
  const path = window.location.pathname.replace(/\/index\.html$/, "").replace(/\/+$/, "");
  return path === "" || path === "/" ? "" : path;
})();

const state = {
  catalog: [],
  editions: [],
  activeEdition: "live",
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
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Erro HTTP ${res.status}`);
  }
  return data;
}

/* === NAVEGAÇÃO === */
function switchTab(tabId) {
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
}

$$(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* === STATUS, EDIÇÕES E CATÁLOGO === */
async function refreshHealthAndEditions() {
  try {
    const health = await api("/api/health");
    const dotStore = $("#dot-store");
    const dotGemini = $("#dot-gemini");
    dotStore.className = `dot ${health.store_connected ? "ok" : "err"}`;
    $("#lbl-store").textContent = health.store_connected
      ? `${health.storage_backend.toUpperCase()} (${health.edicoes_count} edições)`
      : `Erro ${health.storage_backend}`;

    dotGemini.className = `dot ${health.gemini_configured ? "ok" : "warn"}`;
    $("#lbl-gemini").textContent = health.gemini_configured
      ? `Gemini: ${health.gemini_model}`
      : "Gemini API não configurada";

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
  const upNormaSel = $("#up-norma-codigo");
  if (upNormaSel) {
    upNormaSel.innerHTML = normOpts;
    upNormaSel.value = "LC214";
  }

  const box = $("#catalog-checkboxes");
  const defaults = new Set(["CF88", "CTN", "EC132", "LC214", "LC227"]);
  box.innerHTML = state.catalog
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

  // Links Markdown [label](https://...)
  s = s.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a class="md-link" href="$2" target="_blank" rel="noopener noreferrer">$1 ↗</a>'
  );

  // Citações estruturadas [CF88 Art. 156-A | urn:lex:...] -> chip clicável para o Explorador de Grafo
  s = s.replace(
    /\[([^\]|]+)\s*\|\s*(urn:lex:[^\]]+)\]/gi,
    (_, lbl, urn) =>
      `<button type="button" class="cite-chip" onclick="openInGraph('${urn}')">${lbl.trim()}</button>`
  );

  // URLs avulsas fora de href="..."
  s = s.replace(
    /(^|[\s(>])(https?:\/\/[^\s<)]+)/g,
    '$1<a class="md-link" href="$2" target="_blank" rel="noopener noreferrer">$2 ↗</a>'
  );

  // Código inline `...`
  s = s.replace(/`([^`]+)`/g, '<code class="md-code">$1</code>');
  // Negrito **...** e __...__
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/__([^_]+)__/g, "<strong>$1</strong>");
  // Itálico *...*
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

    if (/^\|.+\|$/.test(line)) {
      closeLists();
      closeQuote();
      tableRows.push(line);
      continue;
    }
    flushTable();

    if (!line) {
      closeLists();
      closeQuote();
      continue;
    }

    if (/^([-*_]){3,}$/.test(line)) {
      closeLists();
      closeQuote();
      out.push('<hr class="md-hr" />');
      continue;
    }

    const mHead = line.match(/^(#{1,4})\s+(.+)$/);
    if (mHead) {
      closeLists();
      closeQuote();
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

  flushTable();
  closeLists();
  closeQuote();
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
            }" onclick="openInGraph('${esc(d.urn_fragmento)}')" title="Abrir no Explorador de Grafo">${esc(
              d.rotulo
            )}</button>`
        )
        .join("");

      return `
        <div class="source-card">
          <div class="source-head">
            <div>
              ${tipoBadge}
              <strong>${esc(f.codigo)}</strong> — ${esc(f.nome)}
            </div>
            <div class="source-links">${links.join("")}</div>
          </div>
          ${dispChips ? `<div class="source-chips">${dispChips}</div>` : ""}
          ${f.enunciado ? `<div class="source-snippet">${esc(f.enunciado)}</div>` : ""}
        </div>`;
    })
    .join("");

  return `
    <div class="agent-section">
      <div class="agent-section-title">📚 Fontes Oficiais e Links Diretos</div>
      <div class="sources-grid">${cards}</div>
    </div>`;
}

function renderInlineGraphSection(grafo) {
  const nodes = grafo?.nodes || [];
  const edges = grafo?.edges || [];
  const leiLinks = grafo?.conexoes_entre_leis || [];
  const resumo = grafo?.resumo_relacoes || [];
  if (!nodes.length && !leiLinks.length) return "";

  // Chips de relação macro Lei <-> Lei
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

  // Mini grafo SVG radial/circular interativo
  const width = 680;
  const height = 250;
  const cx = width / 2;
  const cy = height / 2;
  const rx = 250;
  const ry = 88;
  const pos = new Map();

  const centers = nodes.filter((n) => n.group === "center").slice(0, 4);
  const others = nodes.filter((n) => !centers.includes(n)).slice(0, 10);
  const shownNodes = [...centers, ...others];

  if (centers.length === 1) {
    pos.set(centers[0].id, { x: cx, y: cy });
  } else {
    centers.forEach((n, i) => {
      const span = Math.min(260, centers.length * 95);
      const x = cx - span / 2 + (span * i) / Math.max(centers.length - 1, 1);
      pos.set(n.id, { x, y: cy });
    });
  }

  others.forEach((n, i) => {
    const angle = (2 * Math.PI * i) / Math.max(others.length, 1) - Math.PI / 2;
    pos.set(n.id, {
      x: cx + rx * Math.cos(angle),
      y: cy + ry * Math.sin(angle),
    });
  });

  const edgeSvg = edges
    .filter((e) => pos.has(e.source) && pos.has(e.target))
    .map((e) => {
      const a = pos.get(e.source);
      const b = pos.get(e.target);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      return `
        <line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#334666" stroke-width="1.6" />
        <rect x="${mx - 30}" y="${my - 8}" width="60" height="14" rx="4" fill="#0b101b" />
        <text x="${mx}" y="${my + 2}" fill="#93a4c0" font-size="8.5" text-anchor="middle">${esc(e.label)}</text>
      `;
    })
    .join("");

  const nodeSvg = shownNodes
    .map((n) => {
      const p = pos.get(n.id);
      const color = NODE_COLORS[n.group] || "#38bdf8";
      const r = n.group === "center" ? 19 : 14;
      const canOpen = n.id.includes("!");
      const clickAttr = canOpen ? `onclick="openInGraph('${esc(n.id)}')"` : "";
      return `
        <g style="cursor:${canOpen ? "pointer" : "default"}" ${clickAttr}>
          <title>${esc(n.label)} — ${esc(n.snippet || n.id)}</title>
          <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${color}" fill-opacity="0.22" stroke="${color}" stroke-width="2" />
          <text x="${p.x}" y="${p.y + r + 12}" fill="#e6edf7" font-size="10" font-weight="600" text-anchor="middle">${esc(
        n.label.slice(0, 22)
      )}</text>
        </g>`;
    })
    .join("");

  const listHtml = resumo.length
    ? `<ul class="rel-list">${resumo
        .slice(0, 8)
        .map(
          (r) =>
            `<li><strong>${esc(r.origem)}</strong> <code>${esc(r.relacao)}</code> <strong>${esc(
              r.destino
            )}</strong></li>`
        )
        .join("")}</ul>`
    : '<p class="muted">Nenhuma remissão cruzada direta entre os artigos recuperados nesta consulta (clique em qualquer dispositivo acima para expandir no Explorador de Grafo).</p>';

  return `
    <div class="agent-section">
      <div class="agent-section-title">🕸️ Perspectiva do Grafo de Conhecimento (Relações entre Leis e Súmulas)</div>
      ${macroHtml}
      ${
        shownNodes.length > 1
          ? `<svg class="inline-graph-svg" viewBox="0 0 ${width} ${height}">${edgeSvg}${nodeSvg}</svg>`
          : ""
      }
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

  appendChatMessage("user", esc(pergunta), `Você • Edição ${state.activeEdition}`);
  input.value = "";
  const btn = $("#chat-submit");
  btn.disabled = true;
  const loadingMsg = appendChatMessage("assistant", "Consultando grafo de conhecimento e Gemini API...", "Agente • Pesquisando");

  try {
    const resp = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ pergunta, edicao: state.activeEdition }),
    });
    const tags = [];
    if (resp.edicoes_consultadas?.length) {
      tags.push({ text: `Edição: ${resp.edicoes_consultadas.join(", ")}` });
    }
    tags.push({ text: `${resp.tool_calls_used?.length || 0} ferramentas` });
    tags.push({ text: `${resp.fontes?.length || 0} fonte(s) oficiais` });
    if (resp.alertas_vigencia?.length) {
      tags.push({ text: `${resp.alertas_vigencia.length} alerta(s) de vigência`, warn: true });
    }
    loadingMsg.remove();
    const formattedHtml =
      `<div class="md-content">${renderMarkdown(resp.answer)}</div>` +
      renderSourcesSection(resp.fontes) +
      renderInlineGraphSection(resp.grafo_conexoes);
    appendChatMessage("assistant", formattedHtml, "Agente Legal GraphRAG", tags);
  } catch (err) {
    loadingMsg.remove();
    appendChatMessage("assistant", `<span style="color:var(--red)">${esc(err.message)}</span>`, "Erro");
  } finally {
    btn.disabled = false;
  }
});

/* === TAB 2: BUSCA HÍBRIDA === */
$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const query = $("#search-query").value.trim();
  const norma_codigo = $("#search-norma").value || null;
  const incluir_revogados = $("#search-revoked").checked;
  const resultsEl = $("#search-results");
  const metaEl = $("#search-meta");

  resultsEl.innerHTML = '<p class="muted">Executando busca híbrida (BM25 + Semântica + Grafo)...</p>';
  metaEl.classList.add("hidden");

  try {
    const data = await api("/api/search", {
      method: "POST",
      body: JSON.stringify({
        query,
        edicao: state.activeEdition,
        norma_codigo,
        incluir_revogados,
        top_k: 8,
      }),
    });

    metaEl.classList.remove("hidden");
    metaEl.innerHTML = `Intenção: <strong>${esc(data.intent)}</strong> • Pesos: Léxico <strong>${data.weights.lexical}</strong> / Semântico <strong>${data.weights.semantic}</strong> • Encontrados: <strong>${data.total}</strong>`;

    if (!data.hits.length) {
      resultsEl.innerHTML = '<p class="muted">Nenhum dispositivo encontrado. Tente carregar a Base Demo ou ingerir normas no Painel Admin.</p>';
      return;
    }

    resultsEl.innerHTML = data.hits
      .map((h) => {
        const isRev = h.status === "REVOGADO" || h.status === "VETADO";
        const remHtml = (h.remissoes || []).length
          ? h.remissoes.map((r) => `<div>• <strong>${esc(r.rotulo)}</strong> <span class="hit-urn">${esc(r.destino_urn)}</span></div>`).join("")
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
              <button class="btn btn-secondary" onclick="openInGraph('${esc(h.urn_fragmento)}')">Ver no Grafo</button>
              <button class="btn btn-ghost" onclick="openInDiff('${esc(h.urn_fragmento)}')">Diff Versões</button>
            </div>
          </div>
          <div>${esc(h.texto_integral)}</div>
          <div class="score-row">
            <span>Score Final: <strong>${h.score_final.toFixed(4)}</strong></span>
            <span>Léxico (BM25): ${h.score_lexico.toFixed(4)}</span>
            <span>Semântico: ${h.score_semantico.toFixed(4)}</span>
            <span>Grafo/Exato: ${h.score_grafo.toFixed(4)}</span>
            <span>Edição: ${esc(h.edicao)}</span>
          </div>
          <div class="hit-extra">
            <div><strong>Remissões no Grafo</strong>${remHtml}</div>
            <div><strong>Súmulas Vinculadas (STF/STJ)</strong>${sumHtml}</div>
          </div>
        </article>`;
      })
      .join("");
  } catch (err) {
    resultsEl.innerHTML = `<div class="feedback err">${esc(err.message)}</div>`;
  }
});

/* === TAB 3: EXPLORADOR VISUAL DE GRAFO (SVG) === */
const NODE_COLORS = {
  center: "#e5b84b",
  parent: "#60a5fa",
  remissao: "#38bdf8",
  norma: "#34d399",
  sumula: "#a78bfa",
};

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
  const inspector = $("#graph-inspector");
  svg.innerHTML = '<text x="410" y="250" fill="#93a4c0" text-anchor="middle">Carregando subgrafo...</text>';

  try {
    const data = await api(
      `/api/graph/subgraph?urn=${encodeURIComponent(urn)}&edicao=${encodeURIComponent(state.activeEdition)}&depth=${depth}`
    );
    renderSvgGraph(data.nodes, data.edges);
    const center = data.nodes.find((n) => n.group === "center") || data.nodes[0];
    if (center) renderInspector(center);
  } catch (err) {
    svg.innerHTML = `<text x="410" y="250" fill="#f87171" text-anchor="middle">${esc(err.message)}</text>`;
    inspector.innerHTML = `<h3>Erro</h3><p class="muted">${esc(err.message)}</p>`;
  }
}

function renderInspector(node) {
  const canCenter = node.id.includes("!");
  $("#graph-inspector").innerHTML = `
    <h3>${esc(node.label)}</h3>
    <div class="badge ${node.status === "REVOGADO" ? "rev" : "ok"}">${esc(node.status)}</div>
    <div class="hit-urn">${esc(node.id)}</div>
    <p>${esc(node.snippet || "(Sem trecho disponível)")}</p>
    ${
      canCenter
        ? `<button class="btn btn-secondary" onclick="openInGraph('${esc(node.id)}')">Centralizar Grafo Neste Nó</button>`
        : ""
    }
  `;
}

function renderSvgGraph(nodes, edges) {
  const svg = $("#graph-svg");
  const cx = 410;
  const cy = 250;
  const radius = 175;

  const pos = new Map();
  const centerNode = nodes.find((n) => n.group === "center") || nodes[0];
  const others = nodes.filter((n) => n.id !== centerNode.id);

  pos.set(centerNode.id, { x: cx, y: cy });
  others.forEach((n, idx) => {
    const angle = (2 * Math.PI * idx) / Math.max(others.length, 1) - Math.PI / 2;
    pos.set(n.id, {
      x: cx + radius * Math.cos(angle),
      y: cy + radius * Math.sin(angle),
    });
  });

  const edgeSvg = edges
    .map((e) => {
      const a = pos.get(e.source);
      const b = pos.get(e.target);
      if (!a || !b) return "";
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      return `
        <line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#334666" stroke-width="2" />
        <rect x="${mx - 34}" y="${my - 9}" width="68" height="16" rx="4" fill="#0b101b" />
        <text x="${mx}" y="${my + 3}" fill="#93a4c0" font-size="9" text-anchor="middle">${esc(e.label)}</text>
      `;
    })
    .join("");

  const nodeSvg = nodes
    .map((n) => {
      const p = pos.get(n.id);
      const color = NODE_COLORS[n.group] || "#38bdf8";
      const r = n.group === "center" ? 28 : 20;
      return `
        <g class="g-node" data-id="${esc(n.id)}" style="cursor:pointer">
          <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${color}" fill-opacity="0.22" stroke="${color}" stroke-width="2.5" />
          <text x="${p.x}" y="${p.y + r + 15}" fill="#e6edf7" font-size="11" font-weight="600" text-anchor="middle">${esc(n.label.slice(0, 26))}</text>
        </g>
      `;
    })
    .join("");

  svg.innerHTML = edgeSvg + nodeSvg;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  $$("#graph-svg .g-node").forEach((g) => {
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
      <div class="meta-strip">
        Status da comparação: <strong>${res.alterado ? "HOUVE ALTERAÇÃO" : "SEM ALTERAÇÃO"}</strong> • URN: <code>${esc(res.urn_fragmento)}</code>
      </div>
      <div class="diff-cols">
        <div class="card">
          <h3>Edição ${esc(res.edicao_a)} <span class="badge">${esc(va?.status || "AUSENTE")}</span></h3>
          <p>${esc(va?.texto_integral || "(Dispositivo inexistente nesta edição)")}</p>
        </div>
        <div class="card">
          <h3>Edição ${esc(res.edicao_b)} <span class="badge">${esc(vb?.status || "AUSENTE")}</span></h3>
          <p>${esc(vb?.texto_integral || "(Dispositivo inexistente nesta edição)")}</p>
        </div>
      </div>
      <div class="diff-pre">${esc(res.diff_unificado || "(Textos idênticos)")}</div>
    `;
  } catch (err) {
    out.innerHTML = `<div class="feedback err">${esc(err.message)}</div>`;
  }
});

/* === TAB 5: PAINEL ADMINISTRATIVO === */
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
    $("#cfg-gemini-key").value = "";
    $("#cfg-neo4j-pass").value = "";

    const badge = $("#cfg-key-badge");
    badge.className = `badge ${cfg.gemini_api_key_configured ? "ok" : "rev"}`;
    badge.textContent = cfg.gemini_api_key_configured ? "Configurada" : "Não configurada";
    $("#cfg-key-masked").textContent = cfg.gemini_api_key_configured
      ? `Chave salva em ${cfg.env_file}: ${cfg.gemini_api_key_masked}`
      : `Nenhuma chave salva ainda em ${cfg.env_file}.`;
  } catch (err) {
    setFeedback($("#admin-config-feedback"), err.message, false);
  }
}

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
    };
    const keyVal = $("#cfg-gemini-key").value.trim();
    if (keyVal) payload.gemini_api_key = keyVal;
    const passVal = $("#cfg-neo4j-pass").value.trim();
    if (passVal) payload.neo4j_password = passVal;

    await api("/api/admin/config", { method: "PUT", body: JSON.stringify(payload) });
    await loadAdminConfig();
    await refreshHealthAndEditions();
    setFeedback(fb, "Configurações salvas com segurança em .env (permissão 0600) e aplicadas imediatamente.", true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-test-conn").addEventListener("click", async () => {
  const fb = $("#admin-config-feedback");
  setFeedback(fb, "Testando conectividade com Neo4j e Gemini API...", true);
  try {
    const res = await api("/api/admin/test-connections", { method: "POST" });
    const ok = res.neo4j.ok && res.gemini.ok;
    const msg = `Grafo (${res.storage_backend}): ${res.neo4j.ok ? "OK" : "ERRO"} — ${res.neo4j.detail}\nGemini API: ${res.gemini.ok ? "OK" : "ERRO"} — ${res.gemini.detail}`;
    setFeedback(fb, msg, ok);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-init-db").addEventListener("click", async () => {
  const fb = $("#admin-config-feedback");
  try {
    const res = await api("/api/admin/init-db", { method: "POST" });
    setFeedback(fb, `Schema inicializado em ${res.backend} (dimensão vetorial=${res.embedding_dim}).`, true);
    await refreshHealthAndEditions();
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-load-demo").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  setFeedback(fb, "Carregando base de demonstração (v2026.2 + v2027.1-fev)...", true);
  try {
    const res = await api("/api/admin/load-demo", { method: "POST" });
    await refreshHealthAndEditions();
    setFeedback(
      fb,
      `Base demo carregada em ${res.backend}!\n` +
        `• v2026.2: ${res.edicao_1.adicionados} dispositivos adicionados\n` +
        `• v2027.1-fev: ${res.edicao_2.inalterados} inalterados (zero re-embedding), ${res.edicao_2.alterados} alterado, ${res.edicao_2.adicionados} adicionados (LC 227/2026).`,
      true
    );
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
    reader.onerror = () => reject(new Error("Falha ao ler arquivo local."));
    reader.readAsDataURL(file);
  });
}

$("#btn-load-curated-sumulas").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  setFeedback(fb, "Carregando base curada oficial expandida (STF + STJ)...", true);
  try {
    const res = await api("/api/admin/load-curated-sumulas", { method: "POST" });
    setFeedback(
      fb,
      `Base curada persistida em ${res.backend}!\n` +
        `• Total: ${res.total_persistidas} súmulas (${res.stf_vinculantes} Súmulas Vinculantes STF + ${res.stj_sumulas} Súmulas STJ)\n` +
        `• Vínculos INTERPRETA criados no grafo: ${res.vinculos_interpreta}`,
      true
    );
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#upload-sumulas-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#sumulas-feedback");
  const fileInput = $("#up-sum-file");
  const textVal = $("#up-sum-text").value.trim();
  const file = fileInput.files?.[0];

  if (!file && !textVal) {
    setFeedback(fb, "Selecione um arquivo (.html, .json, .txt) ou cole o texto das súmulas.", false);
    return;
  }
  setFeedback(fb, "Processando súmulas e extraindo vínculos INTERPRETA...", true);
  try {
    const payload = {
      tribunal: $("#up-sum-tribunal").value,
      vinculante: $("#up-sum-sv").checked,
      filename: file ? file.name : "colado.txt",
    };
    if (file) {
      payload.content_base64 = await readFileAsBase64(file);
    } else {
      payload.content_text = textVal;
    }
    const res = await api("/api/admin/upload-sumulas", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    fileInput.value = "";
    $("#up-sum-text").value = "";
    setFeedback(
      fb,
      `Importação concluída (${res.arquivo})!\n` +
        `• Tribunal: ${res.tribunal} | Importadas: ${res.total_importadas} (${res.ativas} ativas, ${res.canceladas_ou_revogadas} canceladas/revogadas)\n` +
        `• Vínculos INTERPRETA extraídos: ${res.vinculos_interpreta}\n` +
        `• Amostra: ${res.amostra_ids.join(", ")}`,
      true
    );
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#upload-norma-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#upload-norma-feedback");
  const fileInput = $("#up-norma-file");
  const textVal = $("#up-norma-text").value.trim();
  const file = fileInput.files?.[0];

  if (!file && !textVal) {
    setFeedback(fb, "Selecione um arquivo salvo do Planalto (.html/.htm/.txt) ou cole o texto da lei.", false);
    return;
  }
  setFeedback(fb, "Parseando dispositivos (LC 95/1998), extraindo remissões e calculando diff...", true);
  try {
    const payload = {
      codigo_norma: $("#up-norma-codigo").value,
      edicao: $("#up-norma-edicao").value.trim(),
      anterior: $("#up-norma-anterior").value.trim() || null,
      descricao: $("#up-norma-desc").value.trim(),
      filename: file ? file.name : "norma.txt",
      skip_embeddings: $("#up-norma-skip-emb").checked,
    };
    if (file) {
      payload.content_base64 = await readFileAsBase64(file);
    } else {
      payload.content_text = textVal;
    }
    const res = await api("/api/admin/upload-norma", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const r = res.report;
    fileInput.value = "";
    $("#up-norma-text").value = "";
    await refreshHealthAndEditions();
    setFeedback(
      fb,
      `Norma ${res.norma} importada na edição ${r.edicao_nova} (${res.arquivo})!\n` +
        `• Processados: ${r.total_processados} | Inalterados: ${r.inalterados} (zero re-embedding) | Adicionados: ${r.adicionados} | Alterados: ${r.alterados} | Revogados: ${r.revogados}\n` +
        `• Remissões extraídas: ${res.remissoes_extraidas} | Re-embeddings executados: ${r.reembeddings_necessarios}`,
      true
    );
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-import-sumulas").addEventListener("click", async () => {
  const fb = $("#sumulas-feedback");
  setFeedback(fb, "Consultando portais oficiais STF/STJ e extraindo vínculos INTERPRETA...", true);
  try {
    const res = await api("/api/admin/import-sumulas", {
      method: "POST",
      body: JSON.stringify({
        tribunal: "ALL",
        incluir_vinculantes: true,
        incluir_comuns: true,
        max_pages_stj: 5,
        fallback_seed: true,
      }),
    });
    const lines = res.detalhes.map(
      (d) =>
        `• ${d.tribunal} (${d.origem}): ${d.total_importadas} súmulas (${d.ativas} ativas, ${d.vinculos_extraidos} vínculos INTERPRETA)` +
        (d.avisos?.length ? `\n  Avisos: ${d.avisos.join(" | ")}` : "")
    );
    setFeedback(fb, `Total persistidas no grafo: ${res.total_persistidas}\n${lines.join("\n")}`, true);
  } catch (err) {
    setFeedback(fb, err.message, false);
  }
});

$("#btn-select-tributario").addEventListener("click", () => {
  $$('input[name="ingest_code"]').forEach((cb) => {
    cb.checked = cb.value === "CF88" || cb.dataset.cat === "tributario" || cb.dataset.cat === "reforma_tributaria";
  });
});

$("#btn-select-all").addEventListener("click", () => {
  $$('input[name="ingest_code"]').forEach((cb) => (cb.checked = true));
});

let activeIngestJobId = null;
let ingestPollTimer = null;

function renderIngestJob(job) {
  const box = $("#ingest-progress-box");
  const fill = $("#prog-bar-fill");
  const stageEl = $("#prog-stage-label");
  const msgEl = $("#prog-message");
  const pctEl = $("#prog-percent");
  const totalsEl = $("#prog-totals");
  const pillsEl = $("#prog-normas-pills");
  const logsEl = $("#prog-logs");
  const btnRun = $("#btn-run-ingest");
  const btnCancel = $("#btn-cancel-ingest");

  box.classList.remove("hidden");
  const pct = Math.min(100, Math.max(0, Number(job.percent || 0)));
  fill.style.width = `${pct}%`;
  fill.classList.remove("done", "err");
  if (job.status === "completed") fill.classList.add("done");
  if (job.status === "failed" || job.status === "cancelled") fill.classList.add("err");

  const stageNames = {
    inicializando: "Inicializando",
    schema: "Schema Neo4j",
    download: "Baixando do Planalto",
    embeddings: "Embeddings Gemini",
    persist: "Gravando no Grafo",
    remissoes: "Conectando Remissões",
    concluido: "Concluído",
    cancelado: "Cancelado",
    erro: "Erro",
  };
  stageEl.textContent = `[${stageNames[job.stage] || job.stage}] `;
  msgEl.textContent = job.message || "";
  pctEl.textContent = `${pct.toFixed(0)}%`;

  const t = job.totals || {};
  totalsEl.innerHTML = `
    <span>Normas OK: <strong>${t.normas_ok || 0}/${(job.normas || []).length}</strong></span>
    <span>Dispositivos: <strong>${t.total_processados || 0}</strong></span>
    <span>Inalterados: <strong>${t.inalterados || 0}</strong></span>
    <span>Novos: <strong>${t.adicionados || 0}</strong></span>
    <span>Alterados: <strong>${t.alterados || 0}</strong></span>
    <span>Re-embeddings: <strong>${t.reembeddings_necessarios || 0}</strong></span>
  `;

  pillsEl.innerHTML = (job.normas || [])
    .map(
      (n) =>
        `<span class="norma-pill ${esc(n.status)}" title="${esc(n.detalhe || n.nome)}"><strong>${esc(
          n.codigo
        )}</strong>: ${esc(n.status)}${n.dispositivos ? ` (${n.dispositivos})` : ""}</span>`
    )
    .join("");

  logsEl.textContent = (job.logs || []).join("\n");
  logsEl.scrollTop = logsEl.scrollHeight;

  const isRunning = job.status === "running";
  btnRun.disabled = isRunning;
  btnCancel.classList.toggle("hidden", !isRunning);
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
    const t = job.totals || {};
    if (job.status === "completed") {
      setFeedback(
        fb,
        `Ingestão concluída na edição ${job.edicao}!\n` +
          `Normas concluídas: ${t.normas_ok} (erros parciais: ${t.normas_erro}) | ` +
          `Processados: ${t.total_processados} | Inalterados: ${t.inalterados} | ` +
          `Adicionados: ${t.adicionados} | Alterados: ${t.alterados} | Re-embeddings: ${t.reembeddings_necessarios}` +
          (job.erros_parciais?.length ? `\nAvisos: ${job.erros_parciais.join(" | ")}` : ""),
        true
      );
    } else if (job.status === "cancelled") {
      setFeedback(
        fb,
        `Ingestão cancelada. ${t.normas_ok} norma(s) já concluída(s) foram preservadas no grafo.`,
        false
      );
    } else {
      setFeedback(fb, `Ingestão encerrada com erro: ${job.error || "verifique o log acima."}`, false);
    }
  } catch (err) {
    activeIngestJobId = null;
    $("#btn-run-ingest").disabled = false;
    $("#btn-cancel-ingest").classList.add("hidden");
    setFeedback(fb, `Erro ao consultar progresso do job: ${err.message}`, false);
  }
}

$("#btn-cancel-ingest").addEventListener("click", async () => {
  if (!activeIngestJobId) return;
  try {
    await api(`/api/admin/ingest/jobs/${encodeURIComponent(activeIngestJobId)}/cancel`, {
      method: "POST",
    });
  } catch (err) {
    setFeedback($("#ingest-feedback"), err.message, false);
  }
});

$("#admin-ingest-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = $("#ingest-feedback");
  const codigos = $$('input[name="ingest_code"]:checked').map((cb) => cb.value);
  if (!codigos.length) {
    setFeedback(fb, "Selecione ao menos uma norma no catálogo.", false);
    return;
  }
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

async function resumeActiveJobIfAny() {
  try {
    const data = await api("/api/admin/ingest/jobs");
    const running = (data.jobs || []).find((j) => j.status === "running");
    if (running) {
      activeIngestJobId = running.job_id;
      renderIngestJob(running);
      pollIngestJob(running.job_id);
    }
  } catch {
    // silencioso na inicialização
  }
}

/* === BOOTSTRAP === */
(async function init() {
  await Promise.all([loadCatalog(), loadAdminConfig(), refreshHealthAndEditions()]);
  await resumeActiveJobIfAny();
})();
