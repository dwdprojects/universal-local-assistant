/**
 * Logika Webview Panel Kanan bergaya Antigravity IDE untuk Universal Local Coding Assistant.
 * - 100% Offline: syntax highlighter bawaan multi-bahasa tanpa CDN eksternal.
 * - Antigravity File Change Review: kartu NEW / MODIFIED dengan inline diff merah/hijau,
 *   tombol Diff (Side-by-Side VS Code Diff Editor), Ubah Path, Accept / Reject,
 *   serta Pending Changes Bar (Accept All / Reject All) di atas composer.
 */
(function () {
  const vscode = acquireVsCodeApi();

  const chatContainer = document.getElementById('chatContainer');
  const questionInput = document.getElementById('questionInput');
  const btnSend = document.getElementById('btnSend');
  const btnToggleServer = document.getElementById('btnToggleServer');
  const btnSync = document.getElementById('btnSync');
  const btnContextLang = document.getElementById('btnContextLang');
  const btnVersions = document.getElementById('btnVersions');
  const btnWhatsNew = document.getElementById('btnWhatsNew');
  const btnBrainCache = document.getElementById('btnBrainCache');
  const btnSystemSpecs = document.getElementById('btnSystemSpecs');
  const btnEngineFlag = document.getElementById('btnEngineFlag');
  const btnModelPicker = document.getElementById('btnModelPicker');
  const btnOnlineFlag = document.getElementById('btnOnlineFlag');
  const btnClear = document.getElementById('btnClear');
  const statusDot = document.getElementById('statusDot');
  const syncStatusText = document.getElementById('syncStatusText');
  const loadingBar = document.getElementById('loadingBar');

  const pendingBar = document.getElementById('pendingBar');
  const pendingSummary = document.getElementById('pendingSummary');
  const pendingFileList = document.getElementById('pendingFileList');
  const btnAcceptAll = document.getElementById('btnAcceptAll');
  const btnRejectAll = document.getElementById('btnRejectAll');

  const mentionPopup = document.getElementById('mentionPopup');
  const mentionList = document.getElementById('mentionList');
  const contextMenu = document.getElementById('contextMenu');
  const btnAddContext = document.getElementById('btnAddContext');
  const attachedStrip = document.getElementById('attachedStrip');
  const dropOverlay = document.getElementById('dropOverlay');

  const initialEmptyHtml = chatContainer.innerHTML;
  let currentServerState = 'stopped';
  let chatHistory = (vscode.getState() && vscode.getState().history) || [];

  // State @ Mention, Attached Files, & Attached Images
  let attachedFiles = [];
  let attachedImages = [];
  let mentionFiles = [];
  let mentionActiveIdx = 0;
  let mentionTriggerRange = null; // { start, end }
  let dragCounter = 0;

  // ------------------------------------------------------------------
  // Syntax Highlighter 100% Offline (Multi-Bahasa)
  // ------------------------------------------------------------------
  const KEYWORDS = {
    dart: new Set(['import', 'export', 'class', 'extends', 'implements', 'with', 'mixin', 'enum', 'abstract', 'final', 'const', 'var', 'late', 'required', 'void', 'async', 'await', 'return', 'if', 'else', 'for', 'while', 'switch', 'case', 'try', 'catch', 'finally', 'throw', 'new', 'super', 'this', 'true', 'false', 'null', 'is', 'as', 'in']),
    python: new Set(['import', 'from', 'as', 'def', 'async', 'await', 'class', 'return', 'if', 'elif', 'else', 'for', 'in', 'while', 'try', 'except', 'finally', 'raise', 'with', 'yield', 'pass', 'break', 'continue', 'lambda', 'and', 'or', 'not', 'is', 'True', 'False', 'None']),
    javascript: new Set(['import', 'export', 'default', 'from', 'function', 'async', 'await', 'class', 'extends', 'constructor', 'const', 'let', 'var', 'return', 'if', 'else', 'for', 'of', 'in', 'while', 'try', 'catch', 'finally', 'throw', 'new', 'this', 'super', 'true', 'false', 'null', 'undefined']),
    typescript: new Set(['import', 'export', 'default', 'from', 'function', 'async', 'await', 'class', 'interface', 'type', 'enum', 'extends', 'implements', 'readonly', 'private', 'public', 'protected', 'const', 'let', 'var', 'return', 'if', 'else', 'for', 'of', 'in', 'while', 'try', 'catch', 'finally', 'throw', 'new', 'this', 'true', 'false', 'null', 'undefined']),
    go: new Set(['package', 'import', 'func', 'type', 'struct', 'interface', 'return', 'if', 'else', 'for', 'range', 'switch', 'case', 'default', 'go', 'chan', 'select', 'defer', 'var', 'const', 'make', 'nil', 'true', 'false', 'error']),
    rust: new Set(['use', 'mod', 'pub', 'fn', 'async', 'await', 'struct', 'enum', 'trait', 'impl', 'for', 'let', 'mut', 'const', 'static', 'match', 'if', 'else', 'loop', 'while', 'return', 'where', 'in', 'as', 'ref', 'move', 'self', 'Self', 'true', 'false', 'Ok', 'Err', 'Some', 'None']),
    kotlin: new Set(['package', 'import', 'class', 'data', 'sealed', 'interface', 'object', 'companion', 'enum', 'annotation', 'fun', 'suspend', 'override', 'val', 'var', 'const', 'lateinit', 'by', 'return', 'if', 'else', 'when', 'for', 'while', 'do', 'try', 'catch', 'finally', 'throw', 'is', 'as', 'in', 'out', 'private', 'public', 'internal', 'protected', 'open', 'abstract', 'final', 'inline', 'operator', 'true', 'false', 'null', 'this', 'super', 'it']),
    html: new Set(['DOCTYPE', 'html', 'head', 'body', 'meta', 'title', 'style', 'script', 'main', 'section', 'header', 'footer', 'div', 'span', 'button', 'h1', 'h2', 'p', 'a', 'form', 'input']),
    elixir: new Set(['defmodule', 'def', 'defp', 'do', 'end', 'use', 'alias', 'import', 'if', 'else', 'case', 'cond', 'fn', 'true', 'false', 'nil']),
  };

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function highlightCode(code, lang) {
    const normLang = (lang || 'plaintext').toLowerCase();
    const kwSet = KEYWORDS[normLang] || KEYWORDS.javascript;
    const isHashComment = normLang === 'python' || normLang === 'elixir' || normLang === 'bash';

    const tokenRegex = isHashComment
      ? /(#[^\n]*|"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|@[A-Za-z_][A-Za-z0-9_]*|\b\d+(?:\.\d+)?\b|\b[A-Z][A-Za-z0-9_]*\b|\b[a-zA-Z_][A-Za-z0-9_]*\b)/g
      : /(\/\/[^\n]*|\/\*[\s\S]*?\*\/|`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|@[A-Za-z_][A-Za-z0-9_]*|#\[[^\]]+\]|\b\d+(?:\.\d+)?\b|\b[A-Z][A-Za-z0-9_]*\b|\b[a-zA-Z_][A-Za-z0-9_]*\b)/g;

    let result = '';
    let lastIndex = 0;
    let match;

    while ((match = tokenRegex.exec(code)) !== null) {
      if (match.index > lastIndex) {
        result += escapeHtml(code.slice(lastIndex, match.index));
      }
      const tok = match[0];
      const safe = escapeHtml(tok);

      if ((isHashComment && tok.startsWith('#')) || (!isHashComment && (tok.startsWith('//') || tok.startsWith('/*')))) {
        result += `<span class="tok-cmt">${safe}</span>`;
      } else if (tok.startsWith('"') || tok.startsWith("'") || tok.startsWith('`')) {
        result += `<span class="tok-str">${safe}</span>`;
      } else if (tok.startsWith('@') || tok.startsWith('#[')) {
        result += `<span class="tok-ann">${safe}</span>`;
      } else if (/^\d/.test(tok)) {
        result += `<span class="tok-num">${safe}</span>`;
      } else if (kwSet.has(tok)) {
        result += `<span class="tok-kw">${safe}</span>`;
      } else if (/^[A-Z]/.test(tok)) {
        result += `<span class="tok-type">${safe}</span>`;
      } else {
        result += safe;
      }

      lastIndex = tokenRegex.lastIndex;
    }

    if (lastIndex < code.length) {
      result += escapeHtml(code.slice(lastIndex));
    }
    return result;
  }

  function renderSimpleMarkdown(text) {
    const raw = String(text || '');
    const formatInline = (line) =>
      escapeHtml(line)
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');

    // Pisahkan blok kode fenced (```lang ... ```) agar tidak tampil sebagai backtick mentah
    const parts = raw.split(/(```[a-zA-Z0-9_+-]*[ \t]*\r?\n[\s\S]*?```)/g);
    let html = '';

    for (const part of parts) {
      if (!part) {
        continue;
      }
      const fenceMatch = part.match(/^```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```$/);
      if (fenceMatch) {
        const lang = (fenceMatch[1] || 'plaintext').trim().toLowerCase();
        const codeBody = fenceMatch[2].replace(/\s+$/, '');
        if (!lang || lang === 'bahasa' || lang === 'text' || lang === 'plaintext') {
          html += `<p>${formatInline(codeBody)}</p>`;
        } else {
          html += `<pre class="inline-code-block"><code>${highlightCode(codeBody, lang)}</code></pre>`;
        }
        continue;
      }

      const lines = part.split('\n');
      let inList = false;

      for (const rawLine of lines) {
        const trimmed = rawLine.trim();
        if (trimmed.startsWith('- ') || /^\d+\.\s+/.test(trimmed)) {
          if (!inList) {
            html += '<ul>';
            inList = true;
          }
          const itemText = trimmed.replace(/^-\s+|^\d+\.\s+/, '');
          html += `<li>${formatInline(itemText)}</li>`;
        } else {
          if (inList) {
            html += '</ul>';
            inList = false;
          }
          if (/^#{1,3}\s+/.test(trimmed)) {
            const heading = trimmed.replace(/^#{1,3}\s+/, '');
            html += `<p><strong>${formatInline(heading)}</strong></p>`;
          } else if (trimmed) {
            html += `<p>${formatInline(trimmed)}</p>`;
          }
        }
      }

      if (inList) {
        html += '</ul>';
      }
    }
    return html;
  }

  function saveHistory() {
    // Hindari menyimpan base64 gambar sangat besar ke state webview (gambar asli sudah disimpan di backend/data/brain)
    const compact = chatHistory.slice(-40).map((entry) => {
      if (entry.role === 'user' && Array.isArray(entry.images) && entry.images.length > 0) {
        return { ...entry, images: entry.images.map((im) => ({ fileName: im.fileName })) };
      }
      return entry;
    });
    vscode.setState({ history: compact });
  }

  function scrollToBottom() {
    chatContainer.scrollTop = chatContainer.scrollHeight;
  }

  function bindStarterButtons() {
    chatContainer.querySelectorAll('.starter-item').forEach((btn) => {
      btn.addEventListener('click', () => {
        const prompt = btn.getAttribute('data-prompt') || '';
        sendQuestion(prompt);
      });
    });
  }

  function autoResizeTextarea() {
    questionInput.style.height = 'auto';
    questionInput.style.height = `${Math.min(questionInput.scrollHeight, 140)}px`;
  }

  // ------------------------------------------------------------------
  // Render Kartu File Ringkas Gaya Antigravity (Kode tampil di Editor, bukan menumpuk di Chat!)
  // ------------------------------------------------------------------
  function buildFileChangeCard(proposal, rawCode) {
    const card = document.createElement('div');
    card.className = `change-card status-${proposal.status || 'pending'}`;
    card.setAttribute('data-proposal-id', proposal.id);

    // Baris 1: Badge NEW/MODIFIED + Nama File (klik -> fokus editor) + Statistik (+N -M) + Tombol
    const header = document.createElement('div');
    header.className = 'change-header';

    const fileInfo = document.createElement('div');
    fileInfo.className = 'change-file-info';

    const badge = document.createElement('span');
    badge.className = `change-badge ${proposal.mode === 'create' ? 'badge-create' : 'badge-modify'}`;
    badge.textContent = proposal.mode === 'create' ? 'NEW' : 'MODIFIED';

    const pathBtn = document.createElement('button');
    pathBtn.type = 'button';
    pathBtn.className = 'change-path-btn';
    pathBtn.textContent = proposal.displayPath;
    pathBtn.title = `Buka di editor: ${proposal.targetPath}`;
    pathBtn.addEventListener('click', () => {
      vscode.postMessage({ type: 'openFile', id: proposal.id });
    });

    const stats = document.createElement('span');
    stats.className = 'diff-stats';
    stats.innerHTML =
      `<span class="stat-add">+${proposal.addedCount || 0}</span>` +
      (proposal.removedCount > 0 ? `<span class="stat-del">-${proposal.removedCount}</span>` : '');

    fileInfo.append(badge, pathBtn, stats);

    const tools = document.createElement('div');
    tools.className = 'change-tools';

    if (rawCode && rawCode.trim()) {
      const btnCopy = document.createElement('button');
      btnCopy.type = 'button';
      btnCopy.className = 'code-btn';
      btnCopy.textContent = 'Copy';
      btnCopy.addEventListener('click', () => {
        vscode.postMessage({ type: 'copyCode', code: rawCode });
        btnCopy.textContent = 'Disalin';
        setTimeout(() => (btnCopy.textContent = 'Copy'), 1500);
      });
      tools.appendChild(btnCopy);
    }

    if (proposal.status === 'pending') {
      const btnPath = document.createElement('button');
      btnPath.type = 'button';
      btnPath.className = 'code-btn';
      btnPath.textContent = 'Path';
      btnPath.title = 'Ubah lokasi atau nama file tujuan';
      btnPath.addEventListener('click', () => {
        vscode.postMessage({ type: 'changeTargetPath', id: proposal.id });
      });
      tools.appendChild(btnPath);
    }

    const btnDiff = document.createElement('button');
    btnDiff.type = 'button';
    btnDiff.className = 'code-btn';
    btnDiff.textContent = 'Diff';
    btnDiff.title = 'Buka Side-by-Side Diff Editor di VS Code';
    btnDiff.addEventListener('click', () => {
      vscode.postMessage({ type: 'openDiff', id: proposal.id });
    });
    tools.appendChild(btnDiff);

    header.append(fileInfo, tools);
    card.appendChild(header);

    // Baris 2: Status ringkas + tombol keputusan Reject / Accept (tanpa menumpahkan kode panjang!)
    const footer = document.createElement('div');
    footer.className = 'change-footer';

    if (proposal.status === 'pending') {
      const leftHint = document.createElement('span');
      leftHint.className = 'change-status-label';
      leftHint.textContent =
        proposal.mode === 'create'
          ? 'Preview dibuka di editor'
          : 'Ditampilkan langsung di editor';

      const btnGroup = document.createElement('div');
      btnGroup.className = 'change-decision-btns';

      const btnReject = document.createElement('button');
      btnReject.type = 'button';
      btnReject.className = 'btn-reject';
      btnReject.textContent = 'Reject';
      btnReject.title =
        proposal.mode === 'modify'
          ? 'Batalkan dan kembalikan file ke kondisi semula'
          : 'Batalkan pembuatan file baru';
      btnReject.addEventListener('click', () => {
        vscode.postMessage({ type: 'rejectChange', id: proposal.id });
      });

      const btnAccept = document.createElement('button');
      btnAccept.type = 'button';
      btnAccept.className = 'btn-accept';
      btnAccept.textContent = proposal.mode === 'create' ? 'Accept File' : 'Accept';
      btnAccept.title =
        proposal.mode === 'modify'
          ? 'Simpan perubahan permanen ke file'
          : 'Buat dan simpan file baru ke workspace';
      btnAccept.addEventListener('click', () => {
        vscode.postMessage({ type: 'acceptChange', id: proposal.id });
      });

      btnGroup.append(btnReject, btnAccept);
      footer.append(leftHint, btnGroup);
    } else if (proposal.status === 'accepted') {
      const statusLabel = document.createElement('span');
      statusLabel.className = 'change-status-label change-status-accepted';
      statusLabel.textContent =
        proposal.mode === 'create' ? 'Accepted (File dibuat)' : 'Accepted (Disimpan)';

      const btnOpen = document.createElement('button');
      btnOpen.type = 'button';
      btnOpen.className = 'code-btn';
      btnOpen.textContent = 'Buka File';
      btnOpen.addEventListener('click', () => {
        vscode.postMessage({ type: 'openFile', id: proposal.id });
      });
      footer.append(statusLabel, btnOpen);
    } else {
      const statusLabel = document.createElement('span');
      statusLabel.className = 'change-status-label change-status-rejected';
      statusLabel.textContent =
        proposal.mode === 'modify' ? 'Rejected (Dikembalikan ke semula)' : 'Rejected (Dibatalkan)';
      footer.appendChild(statusLabel);
    }

    card.appendChild(footer);
    return card;
  }

  function updatePendingBar(pendingList) {
    const items = Array.isArray(pendingList) ? pendingList : [];
    if (items.length === 0) {
      pendingBar.classList.add('hidden');
      pendingFileList.innerHTML = '';
      return;
    }

    pendingBar.classList.remove('hidden');
    pendingSummary.textContent = `${items.length} file menunggu review`;
    pendingFileList.innerHTML = '';

    for (const p of items) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'pending-chip';
      chip.title = `Klik untuk review diff ${p.displayPath}`;
      const badgeCls = p.mode === 'create' ? 'badge-create' : 'badge-modify';
      const badgeTxt = p.mode === 'create' ? 'NEW' : 'MOD';
      chip.innerHTML =
        `<span class="change-badge ${badgeCls}">${badgeTxt}</span>` +
        `<span>${escapeHtml(p.fileName)}</span>` +
        `<span class="stat-add">+${p.addedCount}</span>` +
        (p.removedCount > 0 ? `<span class="stat-del">-${p.removedCount}</span>` : '');
      chip.addEventListener('click', () => {
        vscode.postMessage({ type: 'openDiff', id: p.id });
      });
      pendingFileList.appendChild(chip);
    }
  }

  function replaceProposalCardInDom(updatedProposal) {
    // Perbarui state riwayat chat juga
    for (const item of chatHistory) {
      if (item.role === 'assistant' && item.payload && item.payload.proposal && item.payload.proposal.id === updatedProposal.id) {
        item.payload.proposal = updatedProposal;
        const existingCard = chatContainer.querySelector(`[data-proposal-id="${updatedProposal.id}"]`);
        if (existingCard && existingCard.parentNode) {
          const freshCard = buildFileChangeCard(updatedProposal, item.payload.code || '');
          existingCard.parentNode.replaceChild(freshCard, existingCard);
        }
      }
    }
    saveHistory();
  }

  function renderItem(item) {
    const emptyEl = chatContainer.querySelector('.empty-state');
    if (emptyEl) {
      emptyEl.remove();
    }

    const wrapper = document.createElement('div');

    if (item.role === 'user') {
      wrapper.className = 'msg-user';
      wrapper.innerHTML = `
        <div class="msg-user-top">
          <span>Anda</span>
          <span>${escapeHtml(item.contextTag || '')}</span>
        </div>
        <div class="msg-user-body">${escapeHtml(item.text || '')}</div>
      `;
      if (Array.isArray(item.images) && item.images.length > 0) {
        const imgGrid = document.createElement('div');
        imgGrid.className = 'msg-user-images';
        for (const im of item.images) {
          if (im.dataBase64) {
            const imgEl = document.createElement('img');
            imgEl.className = 'msg-user-img';
            imgEl.src = im.dataBase64;
            imgEl.alt = im.fileName || 'Screenshot';
            imgEl.title = im.fileName || 'Screenshot';
            imgGrid.appendChild(imgEl);
          }
        }
        if (imgGrid.children.length > 0) {
          wrapper.appendChild(imgGrid);
        }
      }
      chatContainer.appendChild(wrapper);
      return;
    }

    if (item.role === 'error') {
      wrapper.className = 'msg-error';
      wrapper.innerHTML = `
        <div class="msg-meta-row"><span class="msg-role">Koneksi / Error</span></div>
        <div class="msg-body">${renderSimpleMarkdown(item.text)}</div>
      `;
      if (item.isOffline) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'action-cta';
        btn.textContent = 'Start Backend Server';
        btn.addEventListener('click', () => vscode.postMessage({ type: 'startServer' }));
        wrapper.appendChild(btn);
      }
      chatContainer.appendChild(wrapper);
      return;
    }

    const p = item.payload || {};
    wrapper.className = 'msg-assistant';

    const metaRow = document.createElement('div');
    metaRow.className = 'msg-meta-row';
    metaRow.innerHTML = `
      <span class="msg-role">Universal Assistant</span>
      <span>${escapeHtml(p.meta || '')}</span>
    `;
    wrapper.appendChild(metaRow);

    // Strip Penanda Flag (Opsi 1 Classic / Opsi 2 Ollama / Compare + Online/Offline + Latensi ms)
    if (p.flags) {
      const f = p.flags;
      const strip = document.createElement('div');
      strip.className = 'response-flag-strip';
      const isCompare = f.engine_mode === 'compare';
      const isOllama = f.engine_used === 'hybrid_ollama';
      const primaryTagCls = isCompare ? 'tag-compare' : isOllama ? 'tag-option2' : 'tag-option1';
      const primaryLabel = isCompare
        ? 'FLAG: COMPARE (OPSI 1 vs OPSI 2)'
        : isOllama
          ? `FLAG: OPSI 2 · OLLAMA (${f.ollama_model})`
          : 'FLAG: OPSI 1 · CLASSIC LOCAL';

      const netLabel = f.online_docs_enabled
        ? f.online_docs_used
          ? 'ONLINE DOCS: AKTIF'
          : 'ONLINE DOCS: ON'
        : 'OFFLINE MURNI';

      strip.innerHTML =
        `<span class="resp-flag-tag ${primaryTagCls}">${escapeHtml(primaryLabel)}</span>` +
        `<span class="resp-flag-tag">${escapeHtml(netLabel)}</span>` +
        (f.error_analyzer_hit ? '<span class="resp-flag-tag tag-option1">ERROR ANALYZER</span>' : '') +
        `<span class="resp-flag-tag">${f.latency_ms ?? 0} ms</span>`;
      wrapper.appendChild(strip);
    }

    // Jika mode COMPARE aktif -> tampilkan 2 panel berdampingan (Opsi 1 vs Opsi 2) dengan latensi masing-masing!
    if (p.comparison && p.comparison.option1_classic && p.comparison.option2_ollama) {
      const stack = document.createElement('div');
      stack.className = 'compare-stack';

      const buildComparePanel = (panelData, accentClass) => {
        const panel = document.createElement('div');
        panel.className = 'compare-panel';
        const head = document.createElement('div');
        head.className = 'compare-panel-head';
        head.innerHTML =
          `<span class="resp-flag-tag ${accentClass}">${escapeHtml(panelData.flag_label || '')}</span>` +
          `<span class="compare-latency">${panelData.latency_ms ?? 0} ms</span>`;
        panel.appendChild(head);

        const pBody = document.createElement('div');
        pBody.className = 'compare-panel-body';
        const txt = document.createElement('div');
        txt.className = 'msg-body';
        txt.innerHTML = renderSimpleMarkdown(panelData.answer || '(Tidak ada jawaban)');
        pBody.appendChild(txt);

        if (panelData.code && panelData.code.trim()) {
          const codeLang = panelData.code_language || 'plaintext';
          const cCard = document.createElement('div');
          cCard.className = 'code-card';
          const cBar = document.createElement('div');
          cBar.className = 'code-toolbar';
          const cLang = document.createElement('span');
          cLang.className = 'code-lang';
          cLang.textContent = codeLang;
          const cCopy = document.createElement('button');
          cCopy.type = 'button';
          cCopy.className = 'code-btn';
          cCopy.textContent = 'Copy';
          cCopy.addEventListener('click', () => {
            vscode.postMessage({ type: 'copyCode', code: panelData.code });
            cCopy.textContent = 'Disalin';
            setTimeout(() => (cCopy.textContent = 'Copy'), 1500);
          });
          cBar.append(cLang, cCopy);
          const pre = document.createElement('pre');
          pre.className = 'code-pre';
          pre.innerHTML = highlightCode(panelData.code, codeLang);
          cCard.append(cBar, pre);
          pBody.appendChild(cCard);
        }

        panel.appendChild(pBody);
        return panel;
      };

      stack.appendChild(buildComparePanel(p.comparison.option1_classic, 'tag-option1'));
      stack.appendChild(buildComparePanel(p.comparison.option2_ollama, 'tag-option2'));
      wrapper.appendChild(stack);
      chatContainer.appendChild(wrapper);
      return;
    }

    const bodyDiv = document.createElement('div');
    bodyDiv.className = 'msg-body';
    bodyDiv.innerHTML = renderSimpleMarkdown(p.answer || '');
    wrapper.appendChild(bodyDiv);

    // Jika ada Proposal Perubahan File (NEW / MODIFIED) -> tampilkan Kartu Diff + Accept/Reject!
    if (p.proposal && p.proposal.id) {
      wrapper.appendChild(buildFileChangeCard(p.proposal, p.code || ''));
    } else if (p.code && p.code.trim()) {
      // Fallback blok kode biasa (bila tidak ada proposal)
      const codeLang = p.code_language || 'plaintext';
      const codeCard = document.createElement('div');
      codeCard.className = 'code-card';

      const toolbar = document.createElement('div');
      toolbar.className = 'code-toolbar';

      const langSpan = document.createElement('span');
      langSpan.className = 'code-lang';
      langSpan.textContent = codeLang;

      const actions = document.createElement('div');
      actions.className = 'code-actions';

      const btnCopy = document.createElement('button');
      btnCopy.type = 'button';
      btnCopy.className = 'code-btn';
      btnCopy.textContent = 'Copy';
      btnCopy.addEventListener('click', () => {
        vscode.postMessage({ type: 'copyCode', code: p.code });
        btnCopy.textContent = 'Disalin';
        setTimeout(() => (btnCopy.textContent = 'Copy'), 1500);
      });

      const btnReview = document.createElement('button');
      btnReview.type = 'button';
      btnReview.className = 'code-btn';
      btnReview.textContent = 'Apply Diff';
      btnReview.addEventListener('click', () => {
        vscode.postMessage({ type: 'proposeToActiveFile', code: p.code, language: codeLang });
      });

      const btnInsert = document.createElement('button');
      btnInsert.type = 'button';
      btnInsert.className = 'code-btn';
      btnInsert.textContent = 'Insert';
      btnInsert.addEventListener('click', () => {
        vscode.postMessage({ type: 'insertCode', code: p.code, language: codeLang });
      });

      actions.append(btnCopy, btnReview, btnInsert);
      toolbar.append(langSpan, actions);

      const pre = document.createElement('pre');
      pre.className = 'code-pre';
      pre.innerHTML = highlightCode(p.code, codeLang);

      codeCard.append(toolbar, pre);
      wrapper.appendChild(codeCard);
    }

    if (Array.isArray(p.deprecated_warnings) && p.deprecated_warnings.length > 0) {
      for (const warn of p.deprecated_warnings) {
        const box = document.createElement('div');
        box.className = 'warning-box';
        box.innerHTML = `<strong>Deprecated API:</strong> <code>${escapeHtml(warn.symbol)}</code>: ${escapeHtml(warn.replacement || '')}`;
        wrapper.appendChild(box);
      }
    }

    const sources = Array.isArray(p.sources) ? p.sources : [];
    const sdkVer = p.version_info && p.version_info.installed_sdk_version;
    if (sources.length > 0 || sdkVer) {
      const srcBox = document.createElement('div');
      srcBox.className = 'sources-box';
      for (const s of sources) {
        const line = document.createElement('div');
        const verTag = s.sdk_version ? ` [SDK ${s.sdk_version}]` : '';
        line.textContent = `${s.label}${verTag}`;
        srcBox.appendChild(line);
      }
      if (sdkVer && !sources.some((s) => s.sdk_version)) {
        const verLine = document.createElement('div');
        verLine.textContent = `Versi SDK lokal: ${sdkVer}`;
        srcBox.appendChild(verLine);
      }
      wrapper.appendChild(srcBox);
    }

    if (p.can_learn) {
      const learnBtn = document.createElement('button');
      learnBtn.type = 'button';
      learnBtn.className = 'action-cta';
      learnBtn.textContent = 'Ajari Bot Jawaban Ini (Teach Me)';
      learnBtn.addEventListener('click', () => {
        vscode.postMessage({
          type: 'teachSomething',
          question: p.originalQuestion || '',
          language: p.analysis && p.analysis.language !== 'unknown' ? p.analysis.language : '',
        });
      });
      wrapper.appendChild(learnBtn);
    }

    chatContainer.appendChild(wrapper);
  }

  // ------------------------------------------------------------------
  // @ Mention Autocomplete, File Attachments, & Image Upload/Paste/Drop
  // ------------------------------------------------------------------
  function renderAttachedStrip() {
    if (attachedFiles.length === 0 && attachedImages.length === 0) {
      attachedStrip.classList.add('hidden');
      attachedStrip.innerHTML = '';
      return;
    }

    attachedStrip.classList.remove('hidden');
    attachedStrip.innerHTML = '';

    for (const f of attachedFiles) {
      const chip = document.createElement('span');
      chip.className = 'attached-chip';
      chip.title = f.filePath;
      chip.innerHTML = `<span>@${escapeHtml(f.fileName)}</span>`;

      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'attached-remove';
      rm.textContent = '×';
      rm.title = `Hapus lampiran ${f.fileName}`;
      rm.addEventListener('click', () => {
        attachedFiles = attachedFiles.filter((item) => item.filePath !== f.filePath);
        renderAttachedStrip();
      });

      chip.appendChild(rm);
      attachedStrip.appendChild(chip);
    }

    attachedImages.forEach((im, idx) => {
      const chip = document.createElement('span');
      chip.className = 'attached-img-chip';
      chip.title = im.fileName || 'Screenshot';

      const thumb = document.createElement('img');
      thumb.className = 'attached-img-thumb';
      thumb.src = im.dataBase64;
      thumb.alt = im.fileName || 'Screenshot';

      const label = document.createElement('span');
      label.className = 'attached-img-name';
      label.textContent = im.fileName || 'screenshot.png';

      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'attached-remove';
      rm.textContent = '×';
      rm.title = `Hapus gambar ${im.fileName}`;
      rm.addEventListener('click', () => {
        attachedImages.splice(idx, 1);
        renderAttachedStrip();
      });

      chip.append(thumb, label, rm);
      attachedStrip.appendChild(chip);
    });
  }

  function addAttachedImage(imgObj) {
    if (!imgObj || !imgObj.dataBase64 || attachedImages.length >= 4) {
      return;
    }
    attachedImages.push({
      fileName: imgObj.fileName || `screenshot_${Date.now()}.png`,
      mimeType: imgObj.mimeType || 'image/png',
      dataBase64: imgObj.dataBase64,
    });
    renderAttachedStrip();
  }

  function readImageBlob(file) {
    if (!file || !file.type || !file.type.startsWith('image/')) {
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        addAttachedImage({
          fileName: file.name || `paste_${Date.now()}.png`,
          mimeType: file.type || 'image/png',
          dataBase64: reader.result,
        });
      }
    };
    reader.readAsDataURL(file);
  }

  function addAttachedFile(fileObj) {
    if (!fileObj || !fileObj.filePath) {
      return;
    }
    if (!attachedFiles.some((f) => f.filePath === fileObj.filePath)) {
      attachedFiles.push(fileObj);
      renderAttachedStrip();
    }
  }

  function closeMentionPopup() {
    mentionPopup.classList.add('hidden');
    mentionFiles = [];
    mentionTriggerRange = null;
    mentionActiveIdx = 0;
  }

  function selectMentionFile(fileObj) {
    if (!fileObj) {
      return;
    }

    // Jika yang dipilih di popup @ adalah folder OS (mis. ~/Documents/), langsung drill-down ke isi folder tersebut!
    if (fileObj.isDir) {
      const val = questionInput.value;
      const dirToken = fileObj.relativePath.endsWith('/') ? fileObj.relativePath : `${fileObj.relativePath}/`;
      if (mentionTriggerRange) {
        const before = val.slice(0, mentionTriggerRange.start);
        const after = val.slice(mentionTriggerRange.end);
        const inserted = `@${dirToken}`;
        questionInput.value = before + inserted + after;
        const nextPos = before.length + inserted.length;
        questionInput.setSelectionRange(nextPos, nextPos);
      }
      autoResizeTextarea();
      questionInput.focus();
      detectMentionAtCursor();
      return;
    }

    addAttachedFile(fileObj);

    const val = questionInput.value;
    if (mentionTriggerRange) {
      const before = val.slice(0, mentionTriggerRange.start);
      const after = val.slice(mentionTriggerRange.end);
      const inserted = `@${fileObj.fileName} `;
      questionInput.value = before + inserted + after;
      const nextPos = before.length + inserted.length;
      questionInput.setSelectionRange(nextPos, nextPos);
    } else {
      const prefix = val && !val.endsWith(' ') ? `${val} ` : val;
      questionInput.value = `${prefix}@${fileObj.fileName} `;
    }

    closeMentionPopup();
    autoResizeTextarea();
    questionInput.focus();
  }

  function renderMentionPopup(files) {
    mentionFiles = Array.isArray(files) ? files : [];
    mentionActiveIdx = 0;
    mentionPopup.classList.remove('hidden');
    mentionList.innerHTML = '';

    if (mentionFiles.length === 0) {
      mentionList.innerHTML = '<div class="mention-empty">Tidak ada file atau folder yang cocok.</div>';
      return;
    }

    mentionFiles.forEach((f, idx) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.role = 'option';
      btn.className = idx === mentionActiveIdx ? 'mention-item is-active' : 'mention-item';
      const tagHtml = f.isDir
        ? '<span class="mention-open-tag">Folder</span>'
        : f.isOpen
          ? '<span class="mention-open-tag">Open</span>'
          : '';
      btn.innerHTML =
        `<span class="mention-main">` +
        `<span class="mention-name">${escapeHtml(f.fileName)}</span>` +
        `<span class="mention-path">${escapeHtml(f.relativePath)}</span>` +
        `</span>` +
        tagHtml;
      btn.addEventListener('mousedown', (e) => {
        e.preventDefault();
        selectMentionFile(f);
      });
      mentionList.appendChild(btn);
    });
  }

  function updateMentionHighlight() {
    const items = mentionList.querySelectorAll('.mention-item');
    items.forEach((el, idx) => {
      const active = idx === mentionActiveIdx;
      el.classList.toggle('is-active', active);
      if (active) {
        el.scrollIntoView({ block: 'nearest' });
      }
    });
  }

  function detectMentionAtCursor() {
    const pos = questionInput.selectionStart ?? questionInput.value.length;
    const textBefore = questionInput.value.slice(0, pos);
    const match = textBefore.match(/(^|\s)@([~a-zA-Z0-9_.:/\\-]*)$/);
    if (!match) {
      closeMentionPopup();
      return;
    }

    const query = match[2] || '';
    const atStart = pos - query.length - 1;
    mentionTriggerRange = { start: atStart, end: pos };
    vscode.postMessage({ type: 'searchFiles', query });
  }

  function sendQuestion(raw) {
    const text = (raw !== undefined ? raw : questionInput.value).trim();
    if (!text && attachedImages.length === 0) {
      return;
    }
    const pathsToSend = attachedFiles.map((f) => f.filePath);
    const imagesToSend = attachedImages.slice();
    questionInput.value = '';
    attachedFiles = [];
    attachedImages = [];
    renderAttachedStrip();
    closeMentionPopup();
    autoResizeTextarea();
    vscode.postMessage({
      type: 'ask',
      text,
      attachedPaths: pathsToSend,
      images: imagesToSend,
    });
  }

  btnSend.addEventListener('click', () => sendQuestion());
  function closeContextMenu() {
    if (!contextMenu) {
      return;
    }
    contextMenu.classList.add('hidden');
    if (btnAddContext) {
      btnAddContext.setAttribute('aria-expanded', 'false');
    }
  }

  function triggerMentionAtInput() {
    const val = questionInput.value;
    const sep = val && !val.endsWith(' ') ? ' ' : '';
    questionInput.value = `${val}${sep}@`;
    const end = questionInput.value.length;
    questionInput.setSelectionRange(end, end);
    questionInput.focus();
    detectMentionAtCursor();
  }

  if (btnAddContext && contextMenu) {
    btnAddContext.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = contextMenu.classList.contains('hidden');
      closeMentionPopup();
      contextMenu.classList.toggle('hidden', !willOpen);
      btnAddContext.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });

    contextMenu.querySelectorAll('.context-menu-item').forEach((item) => {
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        const action = item.getAttribute('data-action');
        closeContextMenu();
        if (action === 'pickFiles') {
          vscode.postMessage({ type: 'pickFiles' });
        } else if (action === 'mentionFile') {
          triggerMentionAtInput();
        } else if (action === 'browseOs') {
          vscode.postMessage({ type: 'browseOsFolder' });
        } else if (action === 'teachBot') {
          vscode.postMessage({ type: 'teachSomething' });
        }
      });
    });

    document.addEventListener('click', (e) => {
      if (!contextMenu.contains(e.target) && !btnAddContext.contains(e.target)) {
        closeContextMenu();
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !contextMenu.classList.contains('hidden')) {
        closeContextMenu();
      }
    });
  }

  btnBrainCache.addEventListener('click', () => vscode.postMessage({ type: 'manageBrainCache' }));
  btnSystemSpecs.addEventListener('click', () => vscode.postMessage({ type: 'showSystemSpecs' }));
  btnEngineFlag.addEventListener('click', () => vscode.postMessage({ type: 'switchEngineMode' }));
  btnModelPicker.addEventListener('click', () => vscode.postMessage({ type: 'selectOllamaModel' }));
  btnOnlineFlag.addEventListener('click', () => vscode.postMessage({ type: 'toggleOnlineDocs' }));

  // Paste screenshot langsung dengan Ctrl+V di kotak input!
  questionInput.addEventListener('paste', (e) => {
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) {
      return;
    }
    for (const item of Array.from(items)) {
      if (item.type && item.type.startsWith('image/')) {
        const blob = item.getAsFile();
        if (blob) {
          readImageBlob(blob);
        }
      }
    }
  });

  questionInput.addEventListener('input', () => {
    autoResizeTextarea();
    detectMentionAtCursor();
  });

  questionInput.addEventListener('keydown', (e) => {
    const isPopupOpen = !mentionPopup.classList.contains('hidden');
    if (isPopupOpen) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (mentionFiles.length > 0) {
          mentionActiveIdx = (mentionActiveIdx + 1) % mentionFiles.length;
          updateMentionHighlight();
        }
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (mentionFiles.length > 0) {
          mentionActiveIdx = (mentionActiveIdx - 1 + mentionFiles.length) % mentionFiles.length;
          updateMentionHighlight();
        }
        return;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        if (mentionFiles.length > 0) {
          e.preventDefault();
          selectMentionFile(mentionFiles[mentionActiveIdx]);
          return;
        }
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        closeMentionPopup();
        return;
      }
    }

    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendQuestion();
    }
  });

  // Drag & Drop File dari Explorer / Editor VS Code ke panel chat
  window.addEventListener('dragenter', (e) => {
    e.preventDefault();
    dragCounter += 1;
    dropOverlay.classList.remove('hidden');
  });

  window.addEventListener('dragover', (e) => {
    e.preventDefault();
    if (e.dataTransfer) {
      e.dataTransfer.dropEffect = 'copy';
    }
  });

  window.addEventListener('dragleave', (e) => {
    e.preventDefault();
    dragCounter = Math.max(0, dragCounter - 1);
    if (dragCounter === 0) {
      dropOverlay.classList.add('hidden');
    }
  });

  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dragCounter = 0;
    dropOverlay.classList.add('hidden');
    if (!e.dataTransfer) {
      return;
    }

    // 1. Jika ada file gambar langsung dari OS/File Manager -> baca sebagai thumbnail
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      let handledImg = false;
      const nonImagePaths = [];
      for (const f of Array.from(e.dataTransfer.files)) {
        if (f.type && f.type.startsWith('image/')) {
          readImageBlob(f);
          handledImg = true;
        } else if (f.path) {
          nonImagePaths.push(f.path);
        }
      }
      if (nonImagePaths.length > 0) {
        vscode.postMessage({ type: 'attachDroppedUri', raw: nonImagePaths.join('\n') });
      }
      if (handledImg || nonImagePaths.length > 0) {
        return;
      }
    }

    // 2. URI list dari Explorer atau Tab Editor VS Code
    const raw =
      e.dataTransfer.getData('text/uri-list') ||
      e.dataTransfer.getData('application/vnd.code.uri-list') ||
      e.dataTransfer.getData('text/plain') ||
      '';

    if (raw && raw.trim()) {
      vscode.postMessage({ type: 'attachDroppedUri', raw });
    }
  });

  btnToggleServer.addEventListener('click', () => {
    vscode.postMessage({
      type: currentServerState === 'running' ? 'stopServer' : 'startServer',
    });
  });

  btnSync.addEventListener('click', () => vscode.postMessage({ type: 'syncKnowledge' }));
  btnContextLang.addEventListener('click', () => vscode.postMessage({ type: 'switchLanguage' }));
  btnVersions.addEventListener('click', () => vscode.postMessage({ type: 'showVersions' }));
  btnWhatsNew.addEventListener('click', () => vscode.postMessage({ type: 'whatsNew' }));
  btnAcceptAll.addEventListener('click', () => vscode.postMessage({ type: 'acceptAll' }));
  btnRejectAll.addEventListener('click', () => vscode.postMessage({ type: 'rejectAll' }));
  btnClear.addEventListener('click', () => {
    chatHistory = [];
    attachedFiles = [];
    attachedImages = [];
    renderAttachedStrip();
    saveHistory();
    chatContainer.innerHTML = initialEmptyHtml;
    bindStarterButtons();
    vscode.postMessage({ type: 'newSession' });
  });

  bindStarterButtons();

  window.addEventListener('message', (event) => {
    const msg = event.data;
    if (!msg) {
      return;
    }

    if (msg.type === 'statusUpdate') {
      currentServerState = msg.serverState || 'stopped';
      statusDot.className = `status-dot dot-${currentServerState}`;
      statusDot.title = `Status Backend: ${currentServerState}`;
      btnToggleServer.textContent = currentServerState === 'running' ? 'Stop' : 'Start';
      btnToggleServer.classList.toggle('is-stopped', currentServerState !== 'running');
      syncStatusText.textContent = msg.isSyncing
        ? 'Syncing...'
        : `${msg.symbolsCount || 0} API`;
      syncStatusText.title = `${msg.symbolsCount || 0} API dan ${msg.docsCount || 0} dokumen lokal terindeks`;
      btnContextLang.textContent = msg.contextLabel || 'Auto';
      btnSync.disabled = Boolean(msg.isSyncing);
      btnSync.classList.toggle('syncing', Boolean(msg.isSyncing));

      const cacheMb = typeof msg.cacheMb === 'number' ? msg.cacheMb.toFixed(2) : '0.00';
      const sid = msg.sessionId ? ` | Sesi: ${msg.sessionId}` : '';
      btnBrainCache.title = `Brain & Cache Lokal (${cacheMb} MB${sid})`;
      btnBrainCache.classList.toggle('cache-warn', Boolean(msg.cacheExceedsThreshold));

      // Perbarui pill Flag Engine, Model Coding Ollama, & Online Docs
      const mode = msg.engineMode || 'classic';
      const activeModel = msg.ollamaModel || 'qwen2.5-coder:1.5b';
      btnEngineFlag.className =
        mode === 'compare'
          ? 'flag-pill flag-compare'
          : mode === 'hybrid_llm'
            ? 'flag-pill flag-ollama'
            : 'flag-pill flag-classic';
      btnEngineFlag.textContent =
        mode === 'compare' ? 'Compare' : mode === 'hybrid_llm' ? 'Ollama' : 'Classic';
      btnEngineFlag.title = `Engine Flag: ${mode} (model Ollama: ${activeModel}) | klik untuk ubah`;

      const showModelPill = mode === 'hybrid_llm' || mode === 'compare';
      btnModelPicker.classList.toggle('hidden', !showModelPill);
      const shortModel = activeModel.includes(':') ? activeModel.split(':').pop() : activeModel;
      btnModelPicker.textContent = shortModel || '1.5b';
      btnModelPicker.title = `Model Coding Ollama aktif: ${activeModel} | klik untuk memilih/upgrade model sesuai spek laptop`;

      const isOnline = Boolean(msg.onlineDocsEnabled);
      btnOnlineFlag.className = isOnline ? 'flag-pill flag-online' : 'flag-pill flag-offline';
      btnOnlineFlag.textContent = isOnline ? 'Online Docs' : 'Offline';
      btnOnlineFlag.title = isOnline
        ? 'Online Docs AKTIF (pub.dev, StackOverflow, docs resmi) | klik untuk kembali ke Offline murni'
        : 'Offline murni | klik untuk aktifkan pencarian dokumentasi resmi online';
      return;
    }

    if (msg.type === 'fileSearchResults') {
      if (mentionTriggerRange) {
        renderMentionPopup(msg.files);
      }
      return;
    }

    if (msg.type === 'filesAttached' && Array.isArray(msg.files)) {
      for (const f of msg.files) {
        addAttachedFile(f);
      }
      questionInput.focus();
      return;
    }

    if (msg.type === 'imagesAttached' && Array.isArray(msg.images)) {
      for (const im of msg.images) {
        addAttachedImage(im);
      }
      questionInput.focus();
      return;
    }

    if (msg.type === 'pendingBarUpdate') {
      updatePendingBar(msg.pending);
      return;
    }

    if (msg.type === 'proposalUpdated' && msg.proposal) {
      replaceProposalCardInDom(msg.proposal);
      return;
    }

    if (msg.type === 'loading') {
      loadingBar.classList.toggle('hidden', !msg.value);
      return;
    }

    if (msg.type === 'userMessage') {
      const item = {
        role: 'user',
        text: msg.text,
        contextTag: msg.contextTag,
        images: Array.isArray(msg.images) ? msg.images : [],
      };
      chatHistory.push(item);
      saveHistory();
      renderItem(item);
      scrollToBottom();
      return;
    }

    if (msg.type === 'assistantMessage') {
      const item = { role: 'assistant', payload: msg.payload };
      chatHistory.push(item);
      saveHistory();
      renderItem(item);
      scrollToBottom();
      return;
    }

    if (msg.type === 'errorMessage') {
      const item = { role: 'error', text: msg.text, isOffline: Boolean(msg.isOffline) };
      chatHistory.push(item);
      saveHistory();
      renderItem(item);
      scrollToBottom();
    }
  });

  if (chatHistory.length > 0) {
    chatHistory.forEach(renderItem);
    scrollToBottom();
  }

  vscode.postMessage({ type: 'ready' });
})();
