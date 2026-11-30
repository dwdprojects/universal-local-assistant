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
  const btnMetrics = document.getElementById('btnMetrics');
  const btnPendingQueue = document.getElementById('btnPendingQueue');
  const pendingQueueCount = document.getElementById('pendingQueueCount');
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
  const btnScrollBottom = document.getElementById('btnScrollBottom');

  function setSelectorLabel(btn, text) {
    if (!btn) {
      return;
    }
    const lbl = btn.querySelector('.selector-label');
    if (lbl) {
      lbl.textContent = text;
    } else {
      btn.textContent = text;
    }
  }

  function updateSendReadyState() {
    if (!btnSend) {
      return;
    }
    const ready =
      Boolean((questionInput.value || '').trim()) ||
      attachedImages.length > 0 ||
      attachedSnippets.length > 0;
    btnSend.classList.toggle('is-ready', ready);
  }

  function updateScrollBottomBtn() {
    if (!btnScrollBottom || !chatContainer) {
      return;
    }
    const distFromBottom =
      chatContainer.scrollHeight - chatContainer.scrollTop - chatContainer.clientHeight;
    btnScrollBottom.classList.toggle('hidden', distFromBottom < 120);
  }

  const initialEmptyHtml = chatContainer.innerHTML;
  let currentServerState = 'stopped';
  let chatHistory = (vscode.getState() && vscode.getState().history) || [];

  // State @ Mention, Attached Files, Selected Code Snippets, & Attached Images
  let attachedFiles = [];
  let attachedSnippets = [];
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
    const formatInline = (line) => {
      // Lindungi inline code dulu agar karakter * atau _ di dalam backtick tidak ikut diformat
      const codeTokens = [];
      const withPlaceholders = escapeHtml(line).replace(/`([^`]+)`/g, (_m, codeStr) => {
        const idx = codeTokens.length;
        codeTokens.push(`<code>${codeStr}</code>`);
        return `\u0000CODE${idx}\u0000`;
      });

      const formatted = withPlaceholders
        .replace(
          /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
          '<a href="#" class="ext-link" data-url="$2">$1</a>'
        )
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/~~([^~]+)~~/g, '<del>$1</del>')
        .replace(/(^|[\s([—-])\*([^*\n]+)\*(?=$|[\s.,!?:;)\]—-])/g, '$1<em>$2</em>')
        .replace(
          /(^|[\s(])(https?:\/\/[^\s)<]+)/g,
          '$1<a href="#" class="ext-link" data-url="$2">$2</a>'
        );

      return formatted.replace(/\u0000CODE(\d+)\u0000/g, (_m, i) => codeTokens[Number(i)] || '');
    };

    // Pisahkan seluruh blok kode fenced (```lang atau ``` polos / ```text) agar struktur folder & kode terjaga utuh
    const parts = raw.split(/(```[a-zA-Z0-9_+-]*[ \t]*\r?\n[\s\S]*?```)/g);
    let html = '';

    for (const part of parts) {
      if (!part) {
        continue;
      }
      const fenceMatch = part.match(/^```([a-zA-Z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```$/);
      if (fenceMatch) {
        const rawLang = (fenceMatch[1] || '').trim().toLowerCase();
        const codeBody = fenceMatch[2].replace(/\s+$/, '');
        const isPlain = !rawLang || rawLang === 'text' || rawLang === 'plaintext' || rawLang === 'bahasa';
        const displayLang = isPlain ? 'text' : rawLang;
        const renderedCode = isPlain ? escapeHtml(codeBody) : highlightCode(codeBody, rawLang);
        const encodedCopy = encodeURIComponent(codeBody);
        html +=
          `<div class="md-code-wrap">` +
          `<div class="md-code-head">` +
          `<span class="md-code-lang">${escapeHtml(displayLang)}</span>` +
          `<button type="button" class="code-btn md-copy-btn" data-copy-code="${encodedCopy}">Copy</button>` +
          `</div>` +
          `<pre class="inline-code-block"><code>${renderedCode}</code></pre>` +
          `</div>`;
        continue;
      }

      const lines = part.split('\n');
      let listTag = '';
      let i = 0;

      const closeList = () => {
        if (listTag) {
          html += `</${listTag}>`;
          listTag = '';
        }
      };

      while (i < lines.length) {
        const rawLine = lines[i];
        const trimmed = rawLine.trim();

        // Tabel Markdown GFM sederhana
        if (
          trimmed.startsWith('|') &&
          i + 1 < lines.length &&
          /^\|\s*[-:]+/.test(lines[i + 1].trim())
        ) {
          closeList();
          const parseRow = (r) =>
            r
              .trim()
              .replace(/^\|/, '')
              .replace(/\|$/, '')
              .split('|')
              .map((c) => c.trim());
          const headers = parseRow(trimmed);
          i += 2;
          const bodyRows = [];
          while (i < lines.length && lines[i].trim().startsWith('|')) {
            bodyRows.push(parseRow(lines[i]));
            i += 1;
          }
          html +=
            `<div class="md-table-wrap"><table class="md-table"><thead><tr>` +
            headers.map((h) => `<th>${formatInline(h)}</th>`).join('') +
            `</tr></thead><tbody>` +
            bodyRows
              .map((row) => `<tr>${row.map((c) => `<td>${formatInline(c)}</td>`).join('')}</tr>`)
              .join('') +
            `</tbody></table></div>`;
          continue;
        }

        if (/^---+$|^\*\*\*+$/.test(trimmed)) {
          closeList();
          html += '<hr />';
        } else if (trimmed.startsWith('> ')) {
          closeList();
          html += `<blockquote>${formatInline(trimmed.slice(2))}</blockquote>`;
        } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
          if (listTag !== 'ul') {
            closeList();
            html += '<ul>';
            listTag = 'ul';
          }
          html += `<li>${formatInline(trimmed.slice(2))}</li>`;
        } else if (/^\d+\.\s+/.test(trimmed)) {
          if (listTag !== 'ol') {
            closeList();
            html += '<ol>';
            listTag = 'ol';
          }
          html += `<li>${formatInline(trimmed.replace(/^\d+\.\s+/, ''))}</li>`;
        } else if (/^###\s+/.test(trimmed)) {
          closeList();
          html += `<h4>${formatInline(trimmed.replace(/^###\s+/, ''))}</h4>`;
        } else if (/^##\s+/.test(trimmed)) {
          closeList();
          html += `<h3>${formatInline(trimmed.replace(/^##\s+/, ''))}</h3>`;
        } else if (/^#\s+/.test(trimmed)) {
          closeList();
          html += `<h2>${formatInline(trimmed.replace(/^#\s+/, ''))}</h2>`;
        } else if (trimmed) {
          closeList();
          const isCitation = /^\*Sitasi bukti:/i.test(trimmed);
          html += isCitation
            ? `<p class="citation-note">${formatInline(trimmed)}</p>`
            : `<p>${formatInline(trimmed)}</p>`;
        } else {
          closeList();
        }
        i += 1;
      }

      closeList();
    }
    return html;
  }

  function saveHistory() {
    // Hindari menyimpan base64 gambar sangat besar ke state webview (gambar & rekaman asli sudah tersimpan di backend/data/)
    const compact = chatHistory.slice(-40).map((entry) => {
      if (entry.role === 'user' && Array.isArray(entry.images) && entry.images.length > 0) {
        return { ...entry, images: entry.images.map((im) => ({ fileName: im.fileName })) };
      }
      if (entry.role === 'assistant' && entry.payload && entry.payload.browser_audit && entry.payload.browser_audit.screenshot_data_url) {
        return {
          ...entry,
          payload: {
            ...entry.payload,
            browser_audit: { ...entry.payload.browser_audit, screenshot_data_url: '' },
          },
        };
      }
      return entry;
    });
    vscode.setState({ history: compact });
  }

  function scrollToBottom() {
    chatContainer.scrollTop = chatContainer.scrollHeight;
    updateScrollBottomBtn();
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
      wrapper.className = 'msg-user-wrap';
      const cleanCtx = String(item.contextTag || '').replace(/^File:\s*/i, '').trim();
      if (cleanCtx) {
        const ctxEl = document.createElement('div');
        ctxEl.className = 'msg-user-context';
        ctxEl.textContent = cleanCtx;
        wrapper.appendChild(ctxEl);
      }
      const bubble = document.createElement('div');
      bubble.className = 'msg-user';
      const bodyEl = document.createElement('div');
      bodyEl.className = 'msg-user-body';
      bodyEl.textContent = item.text || '';
      bubble.appendChild(bodyEl);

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
          bubble.appendChild(imgGrid);
        }
      }
      wrapper.appendChild(bubble);
      chatContainer.appendChild(wrapper);
      return;
    }

    if (item.role === 'error') {
      wrapper.className = 'msg-error';
      wrapper.innerHTML = `
        <div class="msg-role">Koneksi / Error</div>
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

    // Ringkasan Metadata 1-Baris Collapsible (Gaya Antigravity "Worked for ...")
    const sourcesList = Array.isArray(p.sources) ? p.sources : [];
    const sdkVer = p.version_info && p.version_info.installed_sdk_version;
    const formatDuration = (ms) => {
      const n = Number(ms || 0);
      if (n >= 1000) {
        return `${(n / 1000).toFixed(1)}s`;
      }
      return `${n} ms`;
    };

    if (p.flags || p.meta || sourcesList.length > 0) {
      const f = p.flags || {};
      const isCompare = f.engine_mode === 'compare';
      const isExternal = f.engine_used === 'external_llm';
      const isAutoOllama = f.engine_used === 'auto_ollama';
      const isOllama = f.engine_used === 'hybrid_ollama' || isAutoOllama;
      const shortModel = (f.ollama_model || '').includes(':')
        ? f.ollama_model.split(':').pop()
        : f.ollama_model || '';

      const engineLabel = isCompare
        ? 'Compare'
        : isExternal
          ? 'Local/LAN Server'
          : isOllama
            ? `Ollama ${shortModel || ''}`.trim()
            : f.engine_mode === 'auto'
              ? 'Fast Local'
              : 'Classic Local';

      const verStatus = p.verified_status || (p.abstained ? 'abstained' : '');
      const confPct = typeof p.confidence === 'number' ? `${Math.round(p.confidence * 100)}%` : '';
      const dotCls =
        verStatus === 'verified'
          ? 'is-verified'
          : verStatus === 'abstained'
            ? 'is-abstained'
            : verStatus === 'unverified'
              ? 'is-unverified'
              : '';

      const summaryPieces = [];
      if (p.flags) {
        summaryPieces.push(engineLabel);
        summaryPieces.push(formatDuration(f.latency_ms ?? 0));
      } else if (p.title) {
        summaryPieces.push(p.title);
      }
      if (verStatus === 'verified') {
        summaryPieces.push(confPct ? `Verified ${confPct}` : 'Verified');
      } else if (verStatus === 'abstained') {
        summaryPieces.push('Abstained');
      } else if (verStatus === 'unverified') {
        summaryPieces.push(confPct ? `Unverified ${confPct}` : 'Unverified');
      }
      if (f.online_docs_used) {
        summaryPieces.push('Web');
      }

      const metaDetails = document.createElement('details');
      metaDetails.className = 'response-meta';

      const summaryEl = document.createElement('summary');
      summaryEl.className = 'response-meta-summary';
      summaryEl.innerHTML =
        (dotCls ? `<span class="meta-status-dot ${dotCls}"></span>` : '') +
        `<span>${escapeHtml(summaryPieces.join(' · ') || 'Detail respons')}</span>` +
        `<svg class="meta-chevron" width="11" height="11" viewBox="0 0 16 16" fill="none">` +
        `<path d="M6 4.2L10 8L6 11.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>` +
        `</svg>`;
      metaDetails.appendChild(summaryEl);

      const drawer = document.createElement('div');
      drawer.className = 'response-meta-drawer';

      const kvItems = [];
      if (p.meta) {
        kvItems.push(`<span class="meta-kv">${escapeHtml(p.meta)}</span>`);
      }
      if (f.brain_mode) {
        kvItems.push(`<span class="meta-kv">Brain: <strong>${escapeHtml(f.brain_mode)}</strong></span>`);
      }
      if (p.flags) {
        kvItems.push(
          `<span class="meta-kv">Jaringan: <strong>${f.online_docs_enabled ? (f.online_docs_used ? 'Web aktif' : 'Web siaga') : 'Offline murni'}</strong></span>`
        );
      }
      if (kvItems.length > 0) {
        const kvRow = document.createElement('div');
        kvRow.className = 'meta-kv-row';
        kvRow.innerHTML = kvItems.join('');
        drawer.appendChild(kvRow);
      }

      if (sourcesList.length > 0 || sdkVer) {
        const srcWrap = document.createElement('div');
        srcWrap.className = 'meta-sources-list';
        for (const s of sourcesList) {
          const line = document.createElement('div');
          const lbl = String(s.label || '');
          const hasVerAlready = s.sdk_version && lbl.includes(String(s.sdk_version));
          const verTag = s.sdk_version && !hasVerAlready ? ` [SDK ${s.sdk_version}]` : '';
          line.textContent = `${lbl}${verTag}`;
          srcWrap.appendChild(line);
        }
        if (sdkVer && !sourcesList.some((s) => s.sdk_version || String(s.label || '').includes(String(sdkVer)))) {
          const verLine = document.createElement('div');
          verLine.textContent = `Versi SDK lokal: ${sdkVer}`;
          srcWrap.appendChild(verLine);
        }
        drawer.appendChild(srcWrap);
      }

      metaDetails.appendChild(drawer);
      wrapper.appendChild(metaDetails);
    }

    const buildWebRefsSection = (refs) => {
      if (!Array.isArray(refs) || refs.length === 0) {
        return null;
      }
      const details = document.createElement('details');
      details.className = 'web-refs-box';
      details.open = true;

      const summary = document.createElement('summary');
      summary.className = 'web-refs-summary';
      const scrapedCount = refs.filter((r) => r && r.scraped).length;
      const scrapedTag = scrapedCount > 0 ? ` · ${scrapedCount} halaman dibaca` : '';
      summary.textContent = `Referensi Web (${refs.length}${scrapedTag})`;
      details.appendChild(summary);

      const list = document.createElement('div');
      list.className = 'web-refs-list';
      refs.forEach((ref, idx) => {
        if (!ref || !ref.url) {
          return;
        }
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 'web-ref-card';
        card.title = `Buka di browser: ${ref.url}`;
        card.addEventListener('click', () => {
          vscode.postMessage({ type: 'openExternalUrl', url: ref.url });
        });

        const topRow = document.createElement('div');
        topRow.className = 'web-ref-top';
        const idxTag = document.createElement('span');
        idxTag.className = 'web-ref-idx';
        idxTag.textContent = `[${idx + 1}]`;
        const domainSpan = document.createElement('span');
        domainSpan.className = 'web-ref-domain';
        domainSpan.textContent = ref.domain || ref.source || 'web';
        topRow.append(idxTag, domainSpan);

        if (ref.scraped) {
          const badge = document.createElement('span');
          badge.className = 'web-ref-scraped';
          badge.textContent = 'Dibaca';
          topRow.appendChild(badge);
        }

        const titleEl = document.createElement('div');
        titleEl.className = 'web-ref-title';
        titleEl.textContent = ref.title || ref.url;

        const snipEl = document.createElement('div');
        snipEl.className = 'web-ref-snippet';
        snipEl.textContent = ref.snippet || '';

        card.append(topRow, titleEl, snipEl);
        list.appendChild(card);
      });

      details.appendChild(list);
      return details;
    };

    const buildAgentStepsSection = (steps) => {
      if (!Array.isArray(steps) || steps.length === 0) {
        return null;
      }
      const box = document.createElement('details');
      box.className = 'agent-steps-box';
      box.open = true;

      const sum = document.createElement('summary');
      sum.className = 'agent-steps-summary';
      sum.textContent = `Langkah Agen Lokal (${steps.length} tahap)`;
      box.appendChild(sum);

      const list = document.createElement('div');
      list.className = 'agent-steps-list';
      for (const st of steps) {
        const row = document.createElement('div');
        row.className = 'agent-step-row';
        const dotCls =
          st.status === 'done'
            ? 'step-dot-ok'
            : st.status === 'warning'
              ? 'step-dot-warn'
              : 'step-dot-err';
        const detailTxt = st.summary || st.detail || '';
        row.innerHTML =
          `<span class="step-dot ${dotCls}"></span>` +
          `<div class="step-body">` +
          `<div class="step-top"><strong>#${st.step} ${escapeHtml(st.title || st.tool || '')}</strong>` +
          `<span class="step-ms">${st.duration_ms ?? 0} ms</span></div>` +
          (detailTxt ? `<div class="step-detail">${escapeHtml(detailTxt)}</div>` : '') +
          `</div>`;
        list.appendChild(row);
      }
      box.appendChild(list);
      return box;
    };

    const buildBrowserRecordingCard = (audit, fallbackArtifactPath) => {
      if (!audit && !fallbackArtifactPath) {
        return null;
      }
      const card = document.createElement('div');
      card.className = 'recording-card';

      if (audit && audit.ok) {
        const head = document.createElement('div');
        head.className = 'recording-head';
        const cErr = Array.isArray(audit.console_errors) ? audit.console_errors.length : 0;
        const fReq = Array.isArray(audit.failed_requests) ? audit.failed_requests.length : 0;
        head.innerHTML =
          `<span class="recording-title">Browser Recording · ${escapeHtml(audit.browser_name || 'Chrome')}</span>` +
          `<span class="recording-pills">` +
          `<span class="rec-pill">HTTP ${escapeHtml(String(audit.http_status || '-'))}</span>` +
          `<span class="rec-pill ${cErr > 0 ? 'rec-pill-err' : 'rec-pill-ok'}">${cErr} Console Err</span>` +
          `<span class="rec-pill ${fReq > 0 ? 'rec-pill-err' : 'rec-pill-ok'}">${fReq} Failed Req</span>` +
          `</span>`;
        card.appendChild(head);

        if (audit.screenshot_data_url) {
          const img = document.createElement('img');
          img.className = 'recording-shot';
          img.src = audit.screenshot_data_url;
          img.alt = `Screenshot ${audit.url || ''}`;
          img.title = 'Klik untuk membuka screenshot penuh';
          const lastShot = Array.isArray(audit.screenshots) && audit.screenshots.length > 0
            ? audit.screenshots[audit.screenshots.length - 1]
            : '';
          if (lastShot) {
            img.style.cursor = 'pointer';
            img.addEventListener('click', () => {
              vscode.postMessage({ type: 'openLocalPath', filePath: lastShot });
            });
          }
          card.appendChild(img);
        }
      }

      const actions = document.createElement('div');
      actions.className = 'recording-actions';
      const addActionBtn = (label, filePath, reveal = false) => {
        if (!filePath) {
          return;
        }
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'code-btn';
        b.textContent = label;
        b.title = filePath;
        b.addEventListener('click', () => {
          vscode.postMessage({ type: 'openLocalPath', filePath, reveal });
        });
        actions.appendChild(b);
      };

      if (audit && audit.video_path) {
        addActionBtn('Buka Video (.webm)', audit.video_path, false);
      }
      const artPath = (audit && audit.html_artifact_path) || fallbackArtifactPath || '';
      if (artPath) {
        addActionBtn('Buka Laporan HTML', artPath, false);
      }
      if (audit && audit.recording_dir) {
        addActionBtn('Folder Rekaman', audit.recording_dir, true);
      }
      if (actions.childElementCount > 0) {
        card.appendChild(actions);
        return card;
      }
      return null;
    };

    const stepsEl = buildAgentStepsSection(p.agent_steps);
    if (stepsEl) {
      wrapper.appendChild(stepsEl);
    }

    const recCardEl = buildBrowserRecordingCard(p.browser_audit, p.html_artifact_path);
    if (recCardEl) {
      wrapper.appendChild(recCardEl);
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
      const cmpProposals = Array.isArray(p.proposals) && p.proposals.length > 0
        ? p.proposals
        : p.proposal && p.proposal.id
          ? [p.proposal]
          : [];
      for (const propItem of cmpProposals) {
        if (propItem && propItem.id) {
          wrapper.appendChild(buildFileChangeCard(propItem, propItem.proposedContent || p.code || ''));
        }
      }
      const cmpRefs = buildWebRefsSection(p.web_references);
      if (cmpRefs) {
        wrapper.appendChild(cmpRefs);
      }
      chatContainer.appendChild(wrapper);
      return;
    }

    const bodyDiv = document.createElement('div');
    bodyDiv.className = 'msg-body';
    bodyDiv.innerHTML = renderSimpleMarkdown(p.answer || '');
    wrapper.appendChild(bodyDiv);

    const singleRefs = buildWebRefsSection(p.web_references);
    if (singleRefs) {
      wrapper.appendChild(singleRefs);
    }

    // Jika ada 1 atau banyak Proposal Perubahan File (NEW / MODIFIED) -> tampilkan Kartu Diff + Accept/Reject!
    const allProposals = Array.isArray(p.proposals) && p.proposals.length > 0
      ? p.proposals
      : p.proposal && p.proposal.id
        ? [p.proposal]
        : [];
    if (allProposals.length > 0) {
      for (const propItem of allProposals) {
        if (propItem && propItem.id) {
          wrapper.appendChild(buildFileChangeCard(propItem, propItem.proposedContent || p.code || ''));
        }
      }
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

    if (p.can_learn) {
      const ctaRow = document.createElement('div');
      ctaRow.style.display = 'flex';
      ctaRow.style.flexWrap = 'wrap';
      ctaRow.style.gap = '8px';

      if (p.abstained && p.flags && p.flags.engine_mode === 'classic' && p.originalQuestion) {
        const autoBtn = document.createElement('button');
        autoBtn.type = 'button';
        autoBtn.className = 'action-cta';
        autoBtn.textContent = 'Aktifkan Auto AI + Web & Jawab Ulang';
        autoBtn.addEventListener('click', () => {
          autoBtn.disabled = true;
          autoBtn.textContent = 'Mengaktifkan Auto AI...';
          vscode.postMessage({
            type: 'enableAutoAiAndRetry',
            query: p.originalQuestion || '',
          });
        });
        ctaRow.appendChild(autoBtn);
      }

      const learnBtn = document.createElement('button');
      learnBtn.type = 'button';
      learnBtn.className = 'action-cta';
      learnBtn.textContent = 'Ajari / Koreksi Jawaban Ini';
      learnBtn.addEventListener('click', () => {
        vscode.postMessage({
          type: 'correctAnswer',
          interactionId: p.interaction_id,
          query: p.originalQuestion || '',
          language: p.analysis && p.analysis.language !== 'unknown' ? p.analysis.language : '',
          code: p.code || '',
        });
      });
      ctaRow.appendChild(learnBtn);
      wrapper.appendChild(ctaRow);
    }

    // Action & Feedback Bar Halus (ikon SVG borderless tanpa kotak kaku)
    if (typeof p.interaction_id === 'number' || p.originalQuestion) {
      const fbBar = document.createElement('div');
      fbBar.className = 'feedback-bar';

      const fbStatus = document.createElement('span');
      fbStatus.className = 'fb-status';

      const btnCopyAns = document.createElement('button');
      btnCopyAns.type = 'button';
      btnCopyAns.className = 'fb-icon-btn';
      btnCopyAns.title = 'Salin jawaban';
      btnCopyAns.innerHTML =
        `<svg width="13" height="13" viewBox="0 0 16 16" fill="none">` +
        `<rect x="5" y="5" width="8.5" height="8.5" rx="1.6" stroke="currentColor" stroke-width="1.3"/>` +
        `<path d="M11 5V3.6A1.6 1.6 0 0 0 9.4 2H3.6A1.6 1.6 0 0 0 2 3.6V9.4A1.6 1.6 0 0 0 3.6 11H5" stroke="currentColor" stroke-width="1.3"/>` +
        `</svg><span>Salin</span>`;
      btnCopyAns.addEventListener('click', () => {
        vscode.postMessage({ type: 'copyCode', code: p.answer || '' });
        fbStatus.textContent = 'Disalin';
        setTimeout(() => {
          if (fbStatus.textContent === 'Disalin') {
            fbStatus.textContent = '';
          }
        }, 1500);
      });

      const btnUp = document.createElement('button');
      btnUp.type = 'button';
      btnUp.className = 'fb-icon-btn';
      btnUp.title = 'Tandai jawaban ini benar & membantu';
      btnUp.innerHTML =
        `<svg width="13" height="13" viewBox="0 0 16 16" fill="none">` +
        `<path d="M5.5 7.2L7.8 2.8C8.3 2.8 9.2 3.3 9.2 4.5V6.5H12.4C13.3 6.5 13.8 7.3 13.5 8.1L12.5 12.2C12.3 12.9 11.7 13.3 11 13.3H5.5M5.5 7.2V13.3M5.5 7.2H3.2C2.8 7.2 2.5 7.5 2.5 7.9V12.6C2.5 13 2.8 13.3 3.2 13.3H5.5" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>` +
        `</svg>`;
      btnUp.addEventListener('click', () => {
        btnUp.classList.add('is-active');
        btnDown.classList.remove('is-down');
        fbStatus.textContent = 'Dicatat membantu';
        vscode.postMessage({
          type: 'rateAnswer',
          action: 'up',
          interactionId: p.interaction_id,
          query: p.originalQuestion || '',
          language: p.analysis && p.analysis.language ? p.analysis.language : '',
        });
      });

      const btnDown = document.createElement('button');
      btnDown.type = 'button';
      btnDown.className = 'fb-icon-btn';
      btnDown.title = 'Tandai jawaban kurang tepat';
      btnDown.innerHTML =
        `<svg width="13" height="13" viewBox="0 0 16 16" fill="none">` +
        `<path d="M10.5 8.8L8.2 13.2C7.7 13.2 6.8 12.7 6.8 11.5V9.5H3.6C2.7 9.5 2.2 8.7 2.5 7.9L3.5 3.8C3.7 3.1 4.3 2.7 5 2.7H10.5M10.5 8.8V2.7M10.5 8.8H12.8C13.2 8.8 13.5 8.5 13.5 8.1V3.4C13.5 3 13.2 2.7 12.8 2.7H10.5" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>` +
        `</svg>`;
      btnDown.addEventListener('click', () => {
        btnDown.classList.add('is-down');
        btnUp.classList.remove('is-active');
        fbStatus.textContent = 'Masuk antrian evaluasi';
        vscode.postMessage({
          type: 'rateAnswer',
          action: 'down',
          interactionId: p.interaction_id,
          query: p.originalQuestion || '',
          language: p.analysis && p.analysis.language ? p.analysis.language : '',
        });
      });

      const btnCorrect = document.createElement('button');
      btnCorrect.type = 'button';
      btnCorrect.className = 'fb-icon-btn';
      btnCorrect.title = 'Koreksi / ajari jawaban yang lebih tepat';
      btnCorrect.innerHTML =
        `<svg width="13" height="13" viewBox="0 0 16 16" fill="none">` +
        `<path d="M11.2 2.8L13.2 4.8L5.6 12.4L2.8 13.2L3.6 10.4L11.2 2.8Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>` +
        `</svg><span>Koreksi</span>`;
      btnCorrect.addEventListener('click', () => {
        vscode.postMessage({
          type: 'correctAnswer',
          interactionId: p.interaction_id,
          query: p.originalQuestion || '',
          language: p.analysis && p.analysis.language !== 'unknown' ? p.analysis.language : '',
          code: p.code || '',
        });
      });

      fbBar.append(btnCopyAns, btnUp, btnDown, btnCorrect);

      if (p.can_save_to_kb && p.originalQuestion && p.answer) {
        const btnSaveKb = document.createElement('button');
        btnSaveKb.type = 'button';
        btnSaveKb.className = 'fb-icon-btn';
        btnSaveKb.title = 'Simpan jawaban ini ke Knowledge Base offline permanen';
        btnSaveKb.innerHTML =
          `<svg width="13" height="13" viewBox="0 0 16 16" fill="none">` +
          `<path d="M4 2.5H12C12.4 2.5 12.75 2.85 12.75 3.25V13.6L8 10.7L3.25 13.6V3.25C3.25 2.85 3.6 2.5 4 2.5Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>` +
          `</svg><span>Simpan ke KB</span>`;
        btnSaveKb.addEventListener('click', () => {
          btnSaveKb.disabled = true;
          btnSaveKb.classList.add('is-active');
          const lbl = btnSaveKb.querySelector('span');
          if (lbl) {
            lbl.textContent = 'Tersimpan';
          }
          fbStatus.textContent = 'Disimpan ke KB offline';
          vscode.postMessage({
            type: 'saveToKb',
            query: p.originalQuestion || '',
            answer: p.answer || '',
            code: p.code || '',
            language: p.analysis && p.analysis.language && p.analysis.language !== 'unknown' ? p.analysis.language : 'general',
            intent: p.analysis && p.analysis.intent ? p.analysis.intent : 'general_qa',
          });
        });
        fbBar.appendChild(btnSaveKb);
      }

      fbBar.appendChild(fbStatus);
      wrapper.appendChild(fbBar);
    }

    chatContainer.appendChild(wrapper);
  }

  // ------------------------------------------------------------------
  // @ Mention Autocomplete, File Attachments, & Image Upload/Paste/Drop
  // ------------------------------------------------------------------
  function getSnippetLangBadge(sn) {
    const ext = (sn.fileName || '').split('.').pop().toLowerCase();
    const map = {
      py: 'PY',
      dart: 'DART',
      kt: 'KT',
      kts: 'KT',
      html: 'HTML',
      htm: 'HTML',
      css: 'CSS',
      js: 'JS',
      ts: 'TS',
      tsx: 'TSX',
      jsx: 'JSX',
      json: 'JSON',
      go: 'GO',
      rs: 'RS',
      java: 'JAVA',
      yaml: 'YAML',
      yml: 'YAML',
    };
    return map[ext] || (sn.languageId || 'CODE').slice(0, 4).toUpperCase();
  }

  function renderAttachedStrip() {
    if (attachedFiles.length === 0 && attachedImages.length === 0 && attachedSnippets.length === 0) {
      attachedStrip.classList.add('hidden');
      attachedStrip.innerHTML = '';
      updateSendReadyState();
      return;
    }

    attachedStrip.classList.remove('hidden');
    attachedStrip.innerHTML = '';
    updateSendReadyState();

    for (const sn of attachedSnippets) {
      const chip = document.createElement('span');
      chip.className = 'attached-snippet-chip';
      const lineRange = sn.endLine > sn.startLine ? `#L${sn.startLine}-${sn.endLine}` : `#L${sn.startLine}`;
      const preview = String(sn.content || '').slice(0, 240);
      chip.title = `${sn.relativePath || sn.fileName}${lineRange}\n\n${preview}`;

      const badge = document.createElement('span');
      badge.className = 'snippet-lang-badge';
      badge.textContent = getSnippetLangBadge(sn);

      const jumpBtn = document.createElement('button');
      jumpBtn.type = 'button';
      jumpBtn.className = 'snippet-jump-btn';
      jumpBtn.innerHTML =
        `<span class="snippet-fname">${escapeHtml(sn.fileName)}</span>` +
        `<span class="snippet-lines">${escapeHtml(lineRange)}</span>`;
      jumpBtn.addEventListener('click', () => {
        vscode.postMessage({
          type: 'openSnippetLocation',
          filePath: sn.filePath,
          startLine: sn.startLine,
          endLine: sn.endLine,
        });
      });

      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'attached-remove';
      rm.textContent = '×';
      rm.title = `Hapus potongan ${sn.fileName}${lineRange}`;
      rm.addEventListener('click', () => {
        attachedSnippets = attachedSnippets.filter((item) => item.id !== sn.id);
        renderAttachedStrip();
      });

      chip.append(badge, jumpBtn, rm);
      attachedStrip.appendChild(chip);
    }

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

  function addAttachedSnippet(sn) {
    if (!sn || !sn.content) {
      return;
    }
    const id = sn.id || `${sn.filePath || sn.fileName}:${sn.startLine}-${sn.endLine}`;
    const existingIdx = attachedSnippets.findIndex((item) => item.id === id);
    const normalized = { ...sn, id };
    if (existingIdx >= 0) {
      attachedSnippets[existingIdx] = normalized;
    } else if (attachedSnippets.length < 4) {
      attachedSnippets.push(normalized);
    }
    renderAttachedStrip();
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
    if (!text && attachedImages.length === 0 && attachedSnippets.length === 0) {
      return;
    }
    const pathsToSend = attachedFiles.map((f) => f.filePath);
    const imagesToSend = attachedImages.slice();
    const snippetsToSend = attachedSnippets.slice();
    questionInput.value = '';
    attachedFiles = [];
    attachedSnippets = [];
    attachedImages = [];
    renderAttachedStrip();
    closeMentionPopup();
    autoResizeTextarea();
    updateSendReadyState();
    vscode.postMessage({
      type: 'ask',
      text,
      attachedPaths: pathsToSend,
      images: imagesToSend,
      selectedSnippets: snippetsToSend,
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
        } else if (action === 'runBrowserAgent') {
          vscode.postMessage({ type: 'runBrowserAgent' });
        } else if (action === 'runCodingAgent') {
          vscode.postMessage({ type: 'runCodingAgent' });
        } else if (action === 'viewBrowserRecordings') {
          vscode.postMessage({ type: 'viewBrowserRecordings' });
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
  if (btnMetrics) {
    btnMetrics.addEventListener('click', () => vscode.postMessage({ type: 'showAccuracyMetrics' }));
  }
  if (btnPendingQueue) {
    btnPendingQueue.addEventListener('click', () => vscode.postMessage({ type: 'confirmPendingKnowledge' }));
  }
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
    updateSendReadyState();
  });

  if (btnScrollBottom) {
    btnScrollBottom.addEventListener('click', () => {
      scrollToBottom();
      updateScrollBottomBtn();
    });
  }
  chatContainer.addEventListener('scroll', updateScrollBottomBtn);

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
    attachedSnippets = [];
    attachedImages = [];
    renderAttachedStrip();
    saveHistory();
    chatContainer.innerHTML = initialEmptyHtml;
    bindStarterButtons();
    vscode.postMessage({ type: 'newSession' });
  });

  chatContainer.addEventListener('click', (e) => {
    const copyBtn = e.target && e.target.closest ? e.target.closest('button.md-copy-btn') : null;
    if (copyBtn) {
      const encoded = copyBtn.getAttribute('data-copy-code') || '';
      if (encoded) {
        vscode.postMessage({ type: 'copyCode', code: decodeURIComponent(encoded) });
        copyBtn.textContent = 'Disalin';
        setTimeout(() => {
          copyBtn.textContent = 'Copy';
        }, 1400);
      }
      return;
    }
    const link = e.target && e.target.closest ? e.target.closest('a.ext-link') : null;
    if (link) {
      e.preventDefault();
      const url = link.getAttribute('data-url');
      if (url) {
        vscode.postMessage({ type: 'openExternalUrl', url });
      }
    }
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

      if (pendingQueueCount) {
        const pCount = Number(msg.pendingCandidatesCount || 0);
        pendingQueueCount.textContent = String(pCount);
        pendingQueueCount.classList.toggle('hidden', pCount <= 0);
      }
      if (btnPendingQueue) {
        const bMode = msg.brainMode || 'from_scratch';
        btnPendingQueue.title = `Antrian Pending Knowledge (${msg.pendingCandidatesCount || 0} pending | Brain: ${bMode})`;
      }

      // Perbarui selector Mode Engine, Model Coding Ollama, & Online Docs
      const mode = msg.engineMode || 'auto';
      const activeModel = msg.ollamaModel || 'qwen2.5-coder:1.5b';
      btnEngineFlag.className =
        mode === 'auto'
          ? 'composer-selector flag-auto'
          : mode === 'compare'
            ? 'composer-selector flag-compare'
            : mode === 'external_llm'
              ? 'composer-selector flag-external'
              : mode === 'hybrid_llm'
                ? 'composer-selector flag-ollama'
                : 'composer-selector flag-classic';
      setSelectorLabel(
        btnEngineFlag,
        mode === 'auto'
          ? 'Auto AI'
          : mode === 'compare'
            ? 'Compare'
            : mode === 'external_llm'
              ? 'Local/LAN'
              : mode === 'hybrid_llm'
                ? 'Ollama'
                : 'Classic'
      );
      btnEngineFlag.title =
        mode === 'auto'
          ? `Auto AI aktif (tool instan + Ollama ${activeModel} otomatis untuk Flutter/Web/API & penalaran) | klik untuk ubah`
          : mode === 'external_llm'
            ? `Engine Flag: Local/LAN Server (${msg.externalLlmUrl || 'auto-detect'}) | klik untuk ubah`
            : `Engine Flag: ${mode} (model Ollama: ${activeModel}) | klik untuk ubah`;

      const showModelPill = mode === 'auto' || mode === 'hybrid_llm' || mode === 'compare';
      btnModelPicker.classList.toggle('hidden', !showModelPill);
      const shortModel = activeModel.includes(':') ? activeModel.split(':').pop() : activeModel;
      setSelectorLabel(btnModelPicker, shortModel || '1.5b');
      btnModelPicker.title = `Model Coding Ollama aktif: ${activeModel} | klik untuk memilih/upgrade model sesuai spek laptop`;

      const isOnline = Boolean(msg.onlineDocsEnabled);
      btnOnlineFlag.className = isOnline
        ? 'composer-subtle-btn flag-online'
        : 'composer-subtle-btn flag-offline';
      btnOnlineFlag.textContent = isOnline ? 'Web' : 'Offline';
      btnOnlineFlag.title = isOnline
        ? 'Web Search & Scraper AKTIF (Web, Wikipedia, pub.dev, StackOverflow + cache 24 jam) | klik untuk Offline murni'
        : 'Offline murni | klik untuk aktifkan Web Search & Scraping referensi web';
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

    if (msg.type === 'snippetAttached' && msg.snippet) {
      addAttachedSnippet(msg.snippet);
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
