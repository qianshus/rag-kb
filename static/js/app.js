/* ============================================================
 * RAG 知识库 · DeepSeek 风格前端（单文件原生 JS）
 * 零第三方依赖 · 流式 SSE · 引用溯源 · Markdown 渲染
 * ============================================================ */
(function () {
  'use strict';

  /* ---------- 常量 ---------- */
  const API = '/api';
  const STREAM_TIMEOUT_MS = 120000;
  const FIRST_CHAR_HINT_MS = 8000;
  const FAST_FLUSH_MS = 25;     // 打字感刷新频率（更快）
  const CHARS_PER_TICK = 2;    // 每次刷新追加的字符数（打字感）

  /* ---------- 工具 ---------- */
  const $ = (id) => document.getElementById(id);
  const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function copyText(text) {
    if (!text) return;
    navigator.clipboard.writeText(text).then(() => toast('已复制'), () => toast('复制失败'));
  }

  function uuid() {
    return 'm' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
  }

  function scrollToBottom(force) {
    const el = messagesEl();
    if (force || state.atBottom) {
      requestAnimationFrame(() => { el.scrollTop = el.scrollHeight; });
    }
  }

  function nearBottom() {
    const el = messagesEl();
    return el.scrollHeight - el.scrollTop - el.clientHeight < 100;
  }

  function updateToBottomBtn() {
    $('to-bottom').classList.toggle('hidden', nearBottom());
  }

  function updateSendBtn() {
    const btn = $('btn-send');
    if (state.streaming) {
      btn.classList.add('stop');
      btn.title = '停止生成';
      btn.innerHTML = '<span class="sq"></span>';
    } else {
      btn.classList.remove('stop');
      btn.title = '发送';
      btn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>';
    }
  }

  function messagesEl() { return $('messages'); }

  /* ---------- Toast ---------- */
  let toastTimer;
  function toast(msg) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    requestAnimationFrame(() => el.classList.add('show'));
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => el.classList.add('hidden'), 220);
    }, 2200);
  }

  /* ---------- 全局状态 ---------- */
  const state = {
    token: localStorage.getItem('rag_token') || '',
    user: null,
    kbs: [],
    kbId: null,
    convs: [],
    convId: null,
    streaming: false,
    controller: null,
    atBottom: true,
  };

  /* ---------- 通用请求 ---------- */
  async function api(path, opt) {
    opt = opt || {};
    const headers = {};
    if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
    let body;
    if (opt.form) body = opt.form;
    else if (opt.body) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(opt.body);
    }
    const r = await fetch(API + path, { method: opt.method || 'GET', headers, body });
    if (r.status === 401) { forceLogout('登录已过期，请重新登录'); throw new Error('未登录'); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || data.message || '请求失败');
    return data;
  }

  /* ---------- Markdown 渲染（增强版） ---------- */
  function codeBlockHtml(lang, code) {
    const langLabel = escapeHtml(lang || 'plaintext');
    return '<div class="code-block">' +
      '<div class="code-head"><span class="code-lang">' + langLabel + '</span>' +
      '<button class="code-copy" type="button">复制</button></div>' +
      '<pre class="code"><code>' + escapeHtml(code) + '</code></pre></div>';
  }

  function tableBlockHtml(header, rows) {
    const th = header.map((c) => '<th>' + renderInline(c) + '</th>').join('');
    const tr = rows.map((r) => '<tr>' + r.map((c) => '<td>' + renderInline(c) + '</td>').join('') + '</tr>').join('');
    return '<div class="table-wrap"><table><thead><tr>' + th + '</tr></thead><tbody>' + tr + '</tbody></table></div>';
  }

  function renderInline(s) {
    if (!s) return '';
    s = escapeHtml(s);
    // 行内代码
    s = s.replace(/`([^`]+)`/g, (_, m) => '<code>' + m + '</code>');
    // 粗斜体
    s = s.replace(/\*\*\*([^*]+)\*\*\*/g, '<strong><em>$1</em></strong>');
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
    // 链接
    s = s.replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    s = s.replace(/(^|\s)(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
    // 引用角标 [1][2]
    s = s.replace(/\[(\d+)\]/g, '<sup class="cite" data-cite="$1">[$1]</sup>');
    return s;
  }

  function mdToHtml(md) {
    if (!md) return '';
    const lines = md.replace(/\r\n/g, '\n').split('\n');
    const out = [];
    let i = 0;
    let inList = null;       // 'ul' / 'ol' / null
    let inQuote = false;
    let quoteBuf = [];
    let paragraph = [];

    function flushParagraph() {
      if (paragraph.length) {
        closeList(); closeQuote();
        out.push('<p>' + renderInline(paragraph.join(' ')) + '</p>');
        paragraph = [];
      }
    }
    function closeList() {
      if (inList) { out.push('</' + inList + '>'); inList = null; }
    }
    function closeQuote() {
      if (inQuote) {
        out.push('<blockquote>' + renderInline(quoteBuf.join(' ')) + '</blockquote>');
        quoteBuf = []; inQuote = false;
      }
    }

    while (i < lines.length) {
      const raw = lines[i];
      const line = raw.trimEnd();

      // 围栏代码块
      const fence = line.match(/^```(\w*)/);
      if (fence) {
        flushParagraph(); closeList(); closeQuote();
        const lang = fence[1];
        const buf = [];
        i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) {
          buf.push(lines[i]); i++;
        }
        i++;
        out.push(codeBlockHtml(lang, buf.join('\n')));
        continue;
      }

      // 标题
      const h = line.match(/^(#{1,4})\s+(.+)$/);
      if (h) {
        flushParagraph(); closeList(); closeQuote();
        const level = h[1].length;
        out.push('<h' + level + '>' + renderInline(h[2].trim()) + '</h' + level + '>');
        i++; continue;
      }

      // 分隔线
      if (/^-{3,}\s*$/.test(line)) {
        flushParagraph(); closeList(); closeQuote();
        out.push('<hr>');
        i++; continue;
      }

      // 表格（必须有 header + 分隔行 + 至少一行）
      if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-+/.test(lines[i + 1])) {
        const header = line.split('|').map((c) => c.trim()).filter((c, idx, arr) => !(idx === 0 && c === '') && !(idx === arr.length - 1 && c === ''));
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes('|')) {
          const cells = lines[i].split('|').map((c) => c.trim())
            .filter((c, idx, arr) => !(idx === 0 && c === '') && !(idx === arr.length - 1 && c === ''));
          if (cells.length) rows.push(cells);
          i++;
        }
        if (rows.length && header.length) {
          flushParagraph(); closeList(); closeQuote();
          out.push(tableBlockHtml(header, rows));
        }
        continue;
      }

      // 引用
      if (/^>\s?/.test(line)) {
        flushParagraph(); closeList();
        inQuote = true;
        quoteBuf.push(line.replace(/^>\s?/, ''));
        i++; continue;
      }
      if (inQuote && line.trim() === '') { closeQuote(); i++; continue; }
      if (inQuote) { quoteBuf.push(line); i++; continue; }

      // 无序列表
      const ul = line.match(/^[-*+]\s+(.+)$/);
      if (ul) {
        flushParagraph(); closeQuote();
        if (inList !== 'ul') { closeList(); out.push('<ul>'); inList = 'ul'; }
        out.push('<li>' + renderInline(ul[1]) + '</li>');
        i++; continue;
      }
      // 有序列表
      const ol = line.match(/^\d+\.\s+(.+)$/);
      if (ol) {
        flushParagraph(); closeQuote();
        if (inList !== 'ol') { closeList(); out.push('<ol>'); inList = 'ol'; }
        out.push('<li>' + renderInline(ol[1]) + '</li>');
        i++; continue;
      }

      // 空行 → 段落
      if (line.trim() === '') {
        flushParagraph(); closeList(); closeQuote();
        i++; continue;
      }

      // 普通段落
      closeList(); closeQuote();
      paragraph.push(line.trim());
      i++;
    }

    flushParagraph(); closeList(); closeQuote();
    return out.join('\n');
  }

  /* ---------- 引用卡片 ---------- */
  function sourcesHtml(list) {
    if (!list || !list.length) return '';
    const items = list.map((s) => {
      const snip = s.snippet || '';
      const hasClamp = snip.length > 90;
      const meta = [
        s.doc_title ? ('《' + escapeHtml(s.doc_title) + '》') : '',
        s.page_no ? ('第 ' + s.page_no + ' 页') : '',
        (typeof s.score === 'number' ? ('相关度 ' + s.score.toFixed(2)) : ''),
      ].filter(Boolean).join(' · ');
      return '<div class="source-card" data-cite="' + Number(s.ref_index || 0) + '">' +
        '<div class="source-badge">' + (s.ref_index || '') + '</div>' +
        '<div class="source-main">' +
        (meta ? ('<div class="source-meta">' + meta + '</div>') : '') +
        '<div class="source-snip' + (hasClamp ? ' clamp' : '') + '">' + escapeHtml(snip) + '</div>' +
        (hasClamp ? '<button type="button" class="src-toggle">展开</button>' : '') +
        '</div></div>';
    }).join('');
    return '<div class="sources">' +
      '<div class="sources-head">📚 引用来源（共 ' + list.length + ' 条）</div>' +
      items + '</div>';
  }

  /* ---------- 消息渲染 ---------- */
  function appendMessage(role, content, opt) {
    opt = opt || {};
    const wrap = document.createElement('div');
    wrap.className = 'msg ' + role;
    wrap.dataset.uid = uuid();
    const isAsst = role === 'assistant';
    const avatar = document.createElement('div');
    avatar.className = 'msg-avatar';
    avatar.textContent = isAsst ? 'K' : ((state.user && (state.user.nickname || state.user.username || 'U').slice(0,1).toUpperCase()) || 'U');
    const body = document.createElement('div');
    body.className = 'msg-body';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    if (isAsst) {
      if (opt.thinking) bubble.innerHTML = '<span class="thinking"><i></i><i></i><i></i></span><span class="thinking-text">正在思考…</span>';
      else bubble.innerHTML = mdToHtml(content);
    } else {
      bubble.textContent = content;
    }
    body.appendChild(bubble);

    // 引用来源（AI）
    let sourcesNode = null;
    if (isAsst && opt.sources && opt.sources.length) {
      sourcesNode = document.createElement('div');
      sourcesNode.innerHTML = sourcesHtml(opt.sources);
      body.appendChild(sourcesNode.firstChild);
    }

    // 操作条
    const acts = document.createElement('div');
    acts.className = 'msg-actions';
    if (role === 'user') {
      acts.innerHTML =
        '<button class="act" data-act="edit" title="修改重发">✎ 修改</button>' +
        '<button class="act" data-act="copy-user" title="复制">📋 复制</button>';
    } else {
      acts.innerHTML =
        '<button class="act" data-act="copy-ai" title="复制">📋 复制</button>' +
        '<button class="act" data-act="regen" title="重新生成">↻ 重新生成</button>';
    }
    body.appendChild(acts);
    wrap.appendChild(avatar);
    wrap.appendChild(body);
    messagesEl().appendChild(wrap);
    scrollToBottom();
    return { wrap, bubble, sourcesNode, md: content || '' };
  }

  function showEmptyHint() {
    const name = (state.user && (state.user.nickname || state.user.username)) || '同学';
    messagesEl().innerHTML =
      '<div class="empty-hint">' +
      '<div class="empty-logo">知</div>' +
      '<h2 class="empty-title">你好，' + escapeHtml(name) + ' 👋</h2>' +
      '<p class="empty-desc">选择一个知识库，输入问题，我会基于文档内容为你解答，并标注引用来源。</p>' +
      '<div class="ex-list">' +
      '<button class="ex-q" data-q="这个知识库包含哪些文档？能回答哪些问题？">📖 这个知识库包含哪些文档？能回答哪些问题？</button>' +
      '<button class="ex-q" data-q="请简要总结一下知识库的主要内容">📝 请简要总结一下知识库的主要内容</button>' +
      '<button class="ex-q" data-q="文档里提到了哪些核心概念或关键数据？">🔍 文档里提到了哪些核心概念或关键数据？</button>' +
      '<button class="ex-q" data-q="请帮我找出文档里的步骤或流程说明">⚙️ 请帮我找出文档里的步骤或流程说明</button>' +
      '</div></div>';
    updateToBottomBtn();
  }

  /* ---------- 发送 ---------- */
  async function send() {
    const input = $('input');
    const q = input.value.trim();
    if (!q || state.streaming) return;
    if (!state.kbId) { toast('请先选择或新建知识库'); return; }
    input.value = '';
    input.style.height = 'auto';
    appendMessage('user', q);
    const aiNode = appendMessage('assistant', '', { thinking: true });
    state.atBottom = true;
    setStreaming(true);
    try {
      await streamChat(q, aiNode);
      await refreshConversations();
    } catch (e) {
      if (e && e.name === 'AbortError') {
        aiNode.bubble.innerHTML = (aiNode.md ? mdToHtml(aiNode.md) : '') + '<div class="stopped-note">已停止生成</div>';
      } else {
        aiNode.bubble.innerHTML = '<p class="up-err">' + escapeHtml(e.message || '生成失败') + '</p>';
      }
    } finally {
      setStreaming(false);
      scrollToBottom();
    }
  }

  function setStreaming(s) {
    state.streaming = s;
    updateSendBtn();
    $('input').disabled = s;
  }

  /* ---------- SSE 流式（带打字感） ---------- */
  async function streamChat(question, node) {
    state.controller = new AbortController();
    const timeoutId = setTimeout(() => state.controller.abort(), STREAM_TIMEOUT_MS);

    const r = await fetch(API + '/chat/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': state.token ? ('Bearer ' + state.token) : '',
      },
      body: JSON.stringify({ kb_id: state.kbId, question, conversation_id: state.convId }),
      signal: state.controller.signal,
    });
    if (!r.ok) {
      clearTimeout(timeoutId);
      let msg = '请求失败';
      try { const d = await r.json(); msg = d.detail || d.message || msg; } catch {}
      throw new Error(msg);
    }

    const reader = r.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buf = '';
    let full = '';           // 完整回答文本
    let flushBuf = '';       // 待逐字输出缓冲
    let answerStart = 0;
    let sources = null;
    let convId = state.convId;
    let title = null;
    let sourcesRendered = false;
    let flushTimer = null;
    let firstCharTimer = null;
    let started = false;
    let latencyStart = Date.now();
    let latencyDone = false;

    function setThinkingText(t) {
      const el = node.bubble.querySelector('.thinking-text');
      if (el) el.textContent = t;
    }
    function appendThinkingDots() {
      const wrap = node.bubble.querySelector('.thinking');
      if (!wrap) return;
    }

    // 打字感定时器：周期性从 flushBuf 中取字符追加到 full
    function startTyper() {
      if (flushTimer) return;
      flushTimer = setInterval(() => {
        if (!flushBuf) return;
        const take = Math.min(CHARS_PER_TICK, flushBuf.length);
        full += flushBuf.slice(0, take);
        flushBuf = flushBuf.slice(take);
        node.md = full;
        node.bubble.innerHTML = mdToHtml(full) + '<span class="cursor"></span>';
        scrollToBottom();
      }, FAST_FLUSH_MS);
    }

    firstCharTimer = setTimeout(() => {
      if (!started) setThinkingText('正在检索并组织答案，请稍候…');
    }, FIRST_CHAR_HINT_MS);

    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const raw = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const lines = raw.split('\n');
          const evt = lines.find((l) => l.startsWith('event:'));
          const dat = lines.find((l) => l.startsWith('data:'));
          if (!dat) continue;
          const event = evt ? evt.slice(6).trim() : 'message';
          let data;
          try { data = JSON.parse(dat.slice(5).trim()); } catch { continue; }

          switch (event) {
            case 'title': {
              // 后端先发 title，带 conversation_id（新建会话时前端靠它拿 id）
              if (data.conversation_id) {
                convId = data.conversation_id;
                state.convId = convId;
              }
              title = data.title;
              answerStart = Date.now();
              setThinkingText('正在检索相关内容…');
              break;
            }
            case 'sources': {
              // 检索结束，给出片段数提示
              const sl = (data.sources || []).length;
              setThinkingText(sl ? ('已找到 ' + sl + ' 条相关片段，正在生成答案…') : '未找到相关内容，正在判断是否拒答…');
              sources = data.sources || [];
              break;
            }
            case 'delta': {
              if (!started) {
                started = true;
                clearTimeout(firstCharTimer);
                node.bubble.innerHTML = '<span class="cursor"></span>';
                startTyper();
              }
              const t = data.text || '';
              flushBuf += t;
              break;
            }
            case 'done': {
              const ms = Date.now() - latencyStart;
              if (!latencyDone) {
                latencyDone = true;
                $('chat-sub').textContent = latencySub(ms);
              }
              // 渲染引用（如果还没渲染过）
              if (sources && sources.length) {
                // 清理旧的引用卡片（避免重生成时重复）
                const old = node.wrap.querySelector('.sources');
                if (old) old.remove();
                const srcWrap = document.createElement('div');
                srcWrap.innerHTML = sourcesHtml(sources);
                node.wrap.querySelector('.msg-body').insertBefore(srcWrap.firstChild, node.wrap.querySelector('.msg-actions'));
                sourcesRendered = true;
              }
              if (title && !state.convId) {
                // 新会话，刷新标题
                $('chat-title').textContent = title;
              }
              break;
            }
            case 'error': {
              throw new Error(data.message || '生成出错');
            }
          }
        }
      }
    } finally {
      clearInterval(flushTimer); flushTimer = null;
      clearTimeout(timeoutId);
      clearTimeout(firstCharTimer);
    }

    // 流结束后，补刷剩余 flushBuf
    if (flushBuf) {
      full += flushBuf; flushBuf = '';
      node.md = full;
    }
    // 去掉光标
    node.bubble.innerHTML = mdToHtml(full);
    // 若 done 未到但流结束，兜底渲染引用
    if (sources && sources.length && !sourcesRendered) {
      const srcWrap = document.createElement('div');
      srcWrap.innerHTML = sourcesHtml(sources);
      const body = node.wrap.querySelector('.msg-body');
      const existing = body.querySelector('.sources');
      if (existing) existing.remove();
      body.insertBefore(srcWrap.firstChild, body.querySelector('.msg-actions'));
    }
    // 拒答提示
    if (/无法回答|未找到相关内容/.test(full) && node.bubble.querySelector('.refused-note') === null) {
      const note = document.createElement('div');
      note.className = 'refused-note';
      note.textContent = '⚠️ 上述内容未在知识库中找到依据，建议补充相关文档或调整问题表述。';
      node.bubble.appendChild(note);
    }
    if (!latencyDone) {
      const ms = Date.now() - latencyStart;
      $('chat-sub').textContent = latencySub(ms);
    }
  }

  function stopStreaming() {
    if (state.controller) {
      state.controller.abort();
      toast('已停止生成');
    }
  }

  /* --------------------------------------------------------- 知识库相关 */
  async function loadKbs() {
    state.kbs = await api('/kb');
    const sel = $('kb-select');
    if (!state.kbs.length) {
      sel.innerHTML = '<option value="">（暂无知识库，点右侧 ＋ 新建）</option>';
      state.kbId = null;
      renderConversations([]);
      $('chat-sub').textContent = '选择一个知识库开始';
      return;
    }
    sel.innerHTML = state.kbs.map((k) =>
      '<option value="' + k.id + '">' + escapeHtml(k.name) + '（' + (k.chunk_count || 0) + ' 片段）</option>'
    ).join('');
    if (!state.kbId || !state.kbs.some((k) => k.id === state.kbId)) {
      state.kbId = state.kbs[0].id;
    }
    sel.value = String(state.kbId);
    updateKbSub();
    await refreshConversations();
  }

  function currentKb() { return state.kbs.find((k) => k.id === state.kbId); }

  function updateKbSub() {
    $('chat-sub').textContent = latencySub(0);
  }

  /** 头部副标题：知识库信息 + 可选本次耗时 */
  function latencySub(ms) {
    const kb = currentKb();
    const parts = [];
    if (kb) parts.push('知识库：' + kb.name + ' · ' + (kb.chunk_count || 0) + ' 片段');
    if (ms) parts.push('本次耗时 ' + (ms / 1000).toFixed(1) + ' 秒');
    return parts.join(' · ') || '选择一个知识库开始';
  }

  async function refreshConversations() {
    if (!state.kbId) { renderConversations([]); return; }
    try {
      state.convs = await api('/chat/conversations?kb_id=' + state.kbId);
    } catch (e) { state.convs = []; }
    renderConversations(state.convs);
  }

  function renderConversations(list) {
    const el = $('conv-list');
    if (!list.length) { el.innerHTML = '<div class="conv-empty muted small">暂无历史会话</div>'; return; }
    el.innerHTML = list.map((c) =>
      '<div class="conv-item' + (c.id === state.convId ? ' active' : '') + '" data-id="' + c.id + '">' +
      '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="flex-shrink:0;opacity:.6"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>' +
      '<span class="conv-text">' + escapeHtml(c.title || '新对话') + '</span>' +
      '<span class="conv-del" data-del="' + c.id + '" title="删除">×</span></div>'
    ).join('');
  }

  async function openConversation(id) {
    state.convId = id;
    renderConversations(state.convs);
    const msgs = await api('/chat/conversations/' + id + '/messages');
    messagesEl().innerHTML = '';
    if (!msgs.length) {
      showEmptyHint();
    }
    msgs.forEach((m) => {
      if (m.role === 'user') appendMessage('user', m.content);
      else appendMessage('assistant', m.content, { sources: m.sources });
    });
    const conv = state.convs.find((c) => c.id === id);
    if (conv) $('chat-title').textContent = conv.title || '新对话';
    updateKbSub();
    scrollToBottom(true);
  }

  function newChat() {
    state.convId = null;
    $('chat-title').textContent = '新对话';
    updateKbSub();
    messagesEl().innerHTML = '';
    showEmptyHint();
    renderConversations(state.convs);
    closeDrawer();
  }

  /* ------------------------------------------------------------ 文档相关 */
  const STATUS_TEXT = {
    pending: '排队中', parsing: '解析中', embedding: '向量化中',
    indexed: '已索引', failed: '失败', duplicated: '已存在',
  };
  const STATUS_ICON = {
    pending: '⏳', parsing: '📄', embedding: '⚡',
    indexed: '✓', failed: '✕', duplicated: '⊚',
  };

  async function doUpload(files) {
    if (!state.kbId) { toast('请先选择知识库'); return; }
    const prog = $('upload-progress');
    prog.innerHTML = '';
    for (const file of files) {
      const row = document.createElement('div');
      row.className = 'up-row';
      row.innerHTML =
        '<div class="up-top"><span class="up-file">' + escapeHtml(file.name) + '</span>' +
        '<span class="up-status muted">上传中…</span></div>' +
        '<div class="up-bar"><i></i></div>';
      prog.appendChild(row);
      const status = row.querySelector('.up-status');
      const bar = row.querySelector('.up-bar');
      try {
        const fd = new FormData();
        fd.append('kb_id', String(state.kbId));
        fd.append('file', file);
        const r = await api('/doc/upload', { method: 'POST', form: fd });
        bar.remove();
        if (r.duplicated) {
          status.innerHTML = '⊚ 已存在，秒传命中';
          status.className = 'up-status up-ok';
        } else if (r.status === 'indexed') {
          status.innerHTML = '✓ 入库完成' + (r.chunk_count ? (' · ' + r.chunk_count + ' 片段') : '');
          status.className = 'up-status up-ok';
        } else {
          status.textContent = r.message || ('状态：' + (STATUS_TEXT[r.status] || r.status));
          status.className = 'up-status up-err';
        }
      } catch (e) {
        bar.remove();
        status.textContent = '✕ ' + (e.message || '上传失败');
        status.className = 'up-status up-err';
      }
    }
    await loadKbs();
  }

  async function showDocs() {
    if (!state.kbId) { toast('请先选择知识库'); return; }
    const list = await api('/doc?kb_id=' + state.kbId);
    const el = $('docs-list');
    if (!list.length) { el.innerHTML = '<p class="muted small">该知识库还没有文档</p>'; openModal('docs-modal'); return; }
    el.innerHTML = list.map((d) =>
      '<div class="doc-row">' +
      '<span style="color:var(--text-sub);margin-right:4px">' + (STATUS_ICON[d.status] || '📄') + '</span>' +
      '<span class="name">' + escapeHtml(d.filename) + '</span>' +
      '<span class="tag ' + escapeHtml(d.status) + '">' + escapeHtml(STATUS_TEXT[d.status] || d.status) + '</span>' +
      '<span class="muted small">' + (d.chunk_count || 0) + ' 片段</span>' +
      '<button class="icon-btn" data-deldoc="' + d.id + '" title="删除">×</button></div>'
    ).join('');
    openModal('docs-modal');
  }

  /* ------------------------------------------------------------ 弹窗控制 */
  function openModal(id) { $(id).classList.remove('hidden'); }
  function closeModal(id) { $(id).classList.add('hidden'); }

  function openDrawer() { document.querySelector('.sidebar').classList.add('open'); $('scrim').classList.remove('hidden'); }
  function closeDrawer() { document.querySelector('.sidebar').classList.remove('open'); $('scrim').classList.add('hidden'); }

  /* ------------------------------------------------------------ 登录状态 */
  function showAuth() {
    $('auth-view').classList.remove('hidden');
    $('main-view').classList.add('hidden');
  }

  function showMain() {
    $('auth-view').classList.add('hidden');
    $('main-view').classList.remove('hidden');
    const nick = (state.user && (state.user.nickname || state.user.username)) || '';
    $('user-name').textContent = nick;
    $('user-avatar').textContent = nick.slice(0,1).toUpperCase() || 'U';
  }

  function forceLogout(msg) {
    state.token = '';
    state.user = null;
    localStorage.removeItem('rag_token');
    showAuth();
    if (msg) toast(msg);
  }

  async function afterLogin(data) {
    state.token = data.token;
    state.user = data.user;
    localStorage.setItem('rag_token', data.token);
    showMain();
    await loadKbs();
    newChat();
  }

  async function bootstrap() {
    if (!state.token) { showAuth(); return; }
    try {
      state.user = await api('/auth/me');
      showMain();
      await loadKbs();
      newChat();
    } catch (e) {
      showAuth();
    }
  }

  /* ------------------------------------------------- 消息操作（复制/重生成） */
  function bubbleText(node) {
    const b = node.querySelector('.bubble');
    return b ? b.textContent : '';
  }

  async function regenerate(node) {
    if (state.streaming) { toast('正在生成，请稍候'); return; }
    let prev = node.previousElementSibling;
    while (prev && !prev.classList.contains('user')) prev = prev.previousElementSibling;
    if (!prev) { toast('找不到对应的问题'); return; }
    const q = bubbleText(prev).trim();
    if (!q) return;
    node.remove();
    const newNode = appendMessage('assistant', '', { thinking: true });
    state.atBottom = true;
    setStreaming(true);
    try {
      await streamChat(q, newNode);
      await refreshConversations();
    } catch (e) {
      if (e && e.name === 'AbortError') {
        newNode.bubble.innerHTML = (newNode.md ? mdToHtml(newNode.md) : '') + '<div class="stopped-note">已停止生成</div>';
      } else {
        newNode.bubble.innerHTML = '<p class="up-err">' + escapeHtml(e.message || '生成失败') + '</p>';
      }
    } finally {
      setStreaming(false);
      scrollToBottom();
    }
  }

  /* --------------------------------------------------------- 引用跳转 */
  function scrollToCite(msgUid, citeIdx) {
    const n = citeIdx ? Number(citeIdx) : 0;
    if (!n) return;
    let scope = document;
    if (msgUid) {
      const m = document.querySelector('.msg[data-uid="' + msgUid + '"]');
      if (m) scope = m;
    }
    const card = scope.querySelector('.source-card[data-cite="' + n + '"]');
    if (!card) return;
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    card.classList.remove('flash');
    void card.offsetWidth;
    card.classList.add('flash');
    setTimeout(() => card.classList.remove('flash'), 1600);
  }

  /* ------------------------------------------------------------ 事件绑定 */
  function bind() {
    // ---- 登录页 tabs ----
    let authTab = 'login';
    document.querySelectorAll('.auth-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        authTab = btn.dataset.tab;
        document.querySelectorAll('.auth-tab').forEach((b) => b.classList.toggle('active', b === btn));
        $('auth-nickname').classList.toggle('hidden', authTab !== 'register');
        $('auth-submit').textContent = authTab === 'register' ? '注册并登录' : '登 录';
        $('auth-error').textContent = '';
      });
    });

    $('auth-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const username = $('auth-username').value.trim();
      const password = $('auth-password').value;
      if (!username || !password) { $('auth-error').textContent = '请填写用户名和密码'; return; }
      $('auth-error').textContent = '';
      $('auth-submit').disabled = true;
      $('auth-submit').textContent = authTab === 'register' ? '注册中…' : '登录中…';
      try {
        const payload = { username: username, password: password };
        if (authTab === 'register') payload.nickname = $('auth-nickname').value.trim();
        const data = await api('/auth/' + (authTab === 'register' ? 'register' : 'login'), { method: 'POST', body: payload });
        await afterLogin(data);
        toast(authTab === 'register' ? '注册成功，欢迎使用' : '登录成功');
      } catch (err) {
        $('auth-error').textContent = err.message || '操作失败';
      } finally {
        $('auth-submit').disabled = false;
        $('auth-submit').textContent = authTab === 'register' ? '注册并登录' : '登 录';
      }
    });

    // ---- 退出 ----
    $('btn-logout').addEventListener('click', () => forceLogout('已退出登录'));

    // ---- 主题 ----
    $('btn-theme').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme');
      const next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('rag_theme', next);
      $('btn-theme').textContent = next === 'dark' ? '☀️' : '🌙';
    });

    // ---- 知识库切换 ----
    $('kb-select').addEventListener('change', (e) => {
      state.kbId = Number(e.target.value) || null;
      state.convId = null;
      updateKbSub();
      newChat();
    });

    // ---- 新建对话 ----
    $('btn-new-chat').addEventListener('click', newChat);

    // ---- 新建知识库弹窗 ----
    $('btn-new-kb').addEventListener('click', () => {
      $('kb-name').value = ''; $('kb-desc').value = '';
      $('kb-chunk').value = 512; $('kb-overlap').value = 64;
      openModal('kb-modal');
      setTimeout(() => $('kb-name').focus(), 100);
    });
    $('kb-create').addEventListener('click', async () => {
      const name = $('kb-name').value.trim();
      if (!name) { toast('请填写知识库名称'); return; }
      try {
        const kb = await api('/kb', {
          method: 'POST',
          body: {
            name: name,
            description: $('kb-desc').value.trim(),
            chunk_size: Number($('kb-chunk').value) || 512,
            chunk_overlap: Number($('kb-overlap').value) || 64,
          },
        });
        closeModal('kb-modal');
        state.kbId = kb.id;
        await loadKbs();
        newChat();
        toast('知识库已创建');
      } catch (e) { toast(e.message || '创建失败'); }
    });

    // ---- 上传文档 ----
    $('btn-upload').addEventListener('click', () => {
      if (!state.kbId) { toast('请先选择或新建知识库'); return; }
      $('upload-progress').innerHTML = '';
      openModal('upload-modal');
    });
    $('file-input').addEventListener('change', async (e) => {
      const files = Array.from(e.target.files || []);
      e.target.value = '';
      if (files.length) await doUpload(files);
    });
    const dz = $('drop-zone');
    ['dragover', 'dragenter'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('over'); }));
    ['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('over'); }));
    dz.addEventListener('drop', async (e) => {
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      if (files.length) await doUpload(files);
    });

    // ---- 文档列表 ----
    $('btn-docs').addEventListener('click', () => showDocs().catch((e) => toast(e.message)));

    // ---- 弹窗关闭 ----
    document.querySelectorAll('[data-close]').forEach((b) =>
      b.addEventListener('click', () => closeModal(b.dataset.close)));
    document.querySelectorAll('.modal').forEach((m) =>
      m.addEventListener('click', (e) => { if (e.target === m) m.classList.add('hidden'); }));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        document.querySelectorAll('.modal:not(.hidden)').forEach((m) => m.classList.add('hidden'));
        if (state.streaming) stopStreaming();
      }
    });

    // ---- 会话列表（点击 / 删除）----
    $('conv-list').addEventListener('click', async (e) => {
      const del = e.target.closest('[data-del]');
      if (del) {
        e.stopPropagation();
        const id = Number(del.dataset.del);
        if (!confirm('删除这个会话？')) return;
        try {
          await api('/chat/conversations/' + id, { method: 'DELETE' });
          if (state.convId === id) newChat();
          await refreshConversations();
          toast('会话已删除');
        } catch (err) { toast(err.message || '删除失败'); }
        return;
      }
      const item = e.target.closest('.conv-item');
      if (item) {
        await openConversation(Number(item.dataset.id));
        closeDrawer();
      }
    });

    // ---- 文档列表删除 ----
    $('docs-list').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-deldoc]');
      if (!btn) return;
      if (!confirm('删除该文档及其向量？')) return;
      try {
        await api('/doc/' + btn.dataset.deldoc, { method: 'DELETE' });
        toast('文档已删除');
        await showDocs();
        await loadKbs();
      } catch (err) { toast(err.message || '删除失败'); }
    });

    // ---- 消息区事件委托：引用角标 / 引用卡片 / 操作条 / 示例问题 / 代码复制 ----
    messagesEl().addEventListener('click', (e) => {
      const cite = e.target.closest('.cite');
      if (cite) {
        const msg = cite.closest('.msg');
        scrollToCite(msg ? msg.dataset.uid : '', cite.dataset.cite);
        return;
      }
      const toggle = e.target.closest('.src-toggle');
      if (toggle) {
        const snip = toggle.previousElementSibling;
        const clamped = snip.classList.toggle('clamp');
        toggle.textContent = clamped ? '展开' : '收起';
        return;
      }
      const codeCopy = e.target.closest('.code-copy');
      if (codeCopy) {
        const block = codeCopy.closest('.code-block');
        const code = block ? block.querySelector('code') : null;
        copyText(code ? code.textContent : '');
        codeCopy.textContent = '已复制';
        setTimeout(() => { codeCopy.textContent = '复制'; }, 1500);
        return;
      }
      const exq = e.target.closest('.ex-q');
      if (exq) {
        $('input').value = exq.dataset.q;
        autoGrow();
        send();
        return;
      }
      const card = e.target.closest('.source-card');
      if (card && !e.target.closest('.src-toggle')) {
        card.classList.remove('flash');
        void card.offsetWidth;
        card.classList.add('flash');
        setTimeout(() => card.classList.remove('flash'), 1600);
        return;
      }
      const act = e.target.closest('.act');
      if (act) {
        const node = act.closest('.msg');
        const a = act.dataset.act;
        if (a === 'copy-user' || a === 'copy-ai') {
          copyText(bubbleText(node));
        } else if (a === 'edit') {
          $('input').value = bubbleText(node).trim();
          autoGrow();
          $('input').focus();
        } else if (a === 'regen') regenerate(node);
      }
    });

    // ---- 滚动监听：控制"回到底部"浮标 ----
    messagesEl().addEventListener('scroll', () => {
      state.atBottom = nearBottom();
      updateToBottomBtn();
    });
    $('to-bottom').addEventListener('click', () => scrollToBottom(true));

    // ---- 发送 / 停止 ----
    $('btn-send').addEventListener('click', () => {
      if (state.streaming) stopStreaming();
      else send();
    });
    const input = $('input');
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
    });
    input.addEventListener('input', autoGrow);

    // ---- 移动端抽屉 ----
    $('btn-drawer').addEventListener('click', openDrawer);
    $('scrim').addEventListener('click', closeDrawer);
  }

  function autoGrow() {
    const el = $('input');
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }

  /* --------------------------------------------------------------- 启动 */
  function initTheme() {
    const saved = localStorage.getItem('rag_theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    $('btn-theme').textContent = saved === 'dark' ? '☀️' : '🌙';
  }

  document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    bind();
    updateSendBtn();
    bootstrap();
  });
})();
