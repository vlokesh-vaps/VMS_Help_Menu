/**
 * VMS Help Assistant — chat.js
 * Pure RAG conversational interface with Markdown rendering, syntax highlighting,
 * multi-session conversation history, theme toggle, and response feedback.
 */

'use strict';

/* ── Configuration & Keys ─────────────────────────────────── */
const API_URL          = '/aichat/api/webhook/chat';
const TIMEOUT_MS       = 35_000;
const STORAGE_KEY      = 'vms_conversations_v1';
const ACTIVE_SESS_KEY  = 'vms_active_session_id';
const THEME_KEY        = 'vms_theme';
const FEEDBACK_KEY     = 'vms_feedback';

/* Starter questions for fresh sessions */
const STARTER_QUESTIONS = [
  'How do I create a new ticket in VMS?',
  'What is the ticket workflow?',
  'How do I assign a ticket to a user?',
  'How do I close or resolve an issue?',
];

/* ── Global State ─────────────────────────────────────────── */
let sessions       = loadSessions();
let activeSessionId = getOrCreateActiveSession();
let isLoading       = false;
let feedbackStore   = loadFeedback();

/* ── DOM Elements ─────────────────────────────────────────── */
const $app           = document.getElementById('app');
const $sidebar       = document.getElementById('chat-sidebar');
const $sidebarBackdrop = document.getElementById('sidebar-backdrop');
const $sidebarToggle = document.getElementById('sidebar-toggle-btn');
const $sidebarClose  = document.getElementById('sidebar-close-btn');
const $sidebarNewBtn = document.getElementById('sidebar-new-chat-btn');
const $headerNewBtn  = document.getElementById('new-chat-btn');
const $sessionList   = document.getElementById('session-list');
const $exportBtn     = document.getElementById('export-chat-btn');
const $clearAllBtn   = document.getElementById('clear-all-btn');
const $themeToggle   = document.getElementById('theme-toggle-btn');
const $msgList       = document.getElementById('message-list');
const $typingRow     = document.getElementById('typing-row');
const $chatForm      = document.getElementById('chat-form');
const $input         = document.getElementById('message-input');
const $sendBtn       = document.getElementById('send-btn');
const $toastCont     = document.getElementById('toast-container');

/* ── Application Initialization ───────────────────────────── */
(function init() {
  initTheme();
  renderSidebarSessions();
  loadActiveConversation();

  // Event Listeners
  $chatForm.addEventListener('submit', onSubmit);
  $input.addEventListener('keydown', onKeydown);
  $input.addEventListener('input', autoResizeInput);
  $sidebarToggle.addEventListener('click', toggleSidebar);
  $sidebarClose.addEventListener('click', closeMobileSidebar);
  $sidebarBackdrop.addEventListener('click', closeMobileSidebar);
  $sidebarNewBtn.addEventListener('click', onNewChat);
  $headerNewBtn.addEventListener('click', onNewChat);
  $exportBtn.addEventListener('click', exportActiveConversation);
  $clearAllBtn.addEventListener('click', onClearAll);
  $themeToggle.addEventListener('click', toggleTheme);

  // Configure Marked if present
  if (typeof marked !== 'undefined') {
    marked.setOptions({
      gfm: true,
      breaks: true,
    });
  }
})();

/* ── Theme Management ─────────────────────────────────────── */
function initTheme() {
  const savedTheme = localStorage.getItem(THEME_KEY);
  if (savedTheme) {
    applyTheme(savedTheme);
  } else {
    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    applyTheme(prefersDark ? 'dark' : 'light');
  }
}

function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem(THEME_KEY, theme);

  // Switch Highlight.js theme style if possible
  const hljsLink = document.getElementById('hljs-theme');
  if (hljsLink) {
    if (theme === 'light') {
      hljsLink.href = 'https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/styles/github.min.css';
    } else {
      hljsLink.href = 'https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/styles/github-dark-dimmed.min.css';
    }
  }
}

function toggleTheme() {
  const current = document.documentElement.getAttribute('data-theme') || 'dark';
  applyTheme(current === 'dark' ? 'light' : 'dark');
}

/* ── Sidebar Navigation (Desktop & Mobile) ────────────────── */
function toggleSidebar() {
  const isMobile = window.innerWidth <= 768;
  if (isMobile) {
    const isOpen = $sidebar.classList.contains('mobile-open');
    if (isOpen) {
      closeMobileSidebar();
    } else {
      $sidebar.classList.add('mobile-open');
      $sidebarBackdrop.classList.add('active');
    }
  } else {
    $sidebar.classList.toggle('collapsed');
  }
}

function closeMobileSidebar() {
  $sidebar.classList.remove('mobile-open');
  $sidebarBackdrop.classList.remove('active');
}

/* ── Session & Storage Engine ─────────────────────────────── */
function loadSessions() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function saveSessions() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(sessions));
  } catch (err) {
    console.warn('LocalStorage quota exceeded or unavailable', err);
  }
}

function getOrCreateActiveSession() {
  let activeId = localStorage.getItem(ACTIVE_SESS_KEY);
  if (!activeId || !sessions.find(s => s.id === activeId)) {
    if (sessions.length > 0) {
      activeId = sessions[0].id;
    } else {
      const newSession = createNewSessionObject('New Conversation');
      sessions.unshift(newSession);
      saveSessions();
      activeId = newSession.id;
    }
    localStorage.setItem(ACTIVE_SESS_KEY, activeId);
  }
  return activeId;
}

function createNewSessionObject(title = 'New Conversation') {
  return {
    id: crypto.randomUUID(),
    title: title,
    created_at: Date.now(),
    updated_at: Date.now(),
    messages: []
  };
}

function getActiveSession() {
  return sessions.find(s => s.id === activeSessionId) || null;
}

function renderSidebarSessions() {
  $sessionList.innerHTML = '';
  if (sessions.length === 0) {
    const emptyNotice = document.createElement('div');
    emptyNotice.className = 'session-item';
    emptyNotice.style.cursor = 'default';
    emptyNotice.style.color = 'var(--text-muted)';
    emptyNotice.textContent = 'No past conversations';
    $sessionList.appendChild(emptyNotice);
    return;
  }

  sessions.forEach(sess => {
    const item = document.createElement('div');
    item.className = `session-item ${sess.id === activeSessionId ? 'active' : ''}`;
    item.setAttribute('role', 'listitem');
    item.setAttribute('data-id', sess.id);

    item.innerHTML = `
      <div class="session-item-content">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path>
        </svg>
        <span class="session-item-title" title="${escapeHtml(sess.title)}">${escapeHtml(sess.title)}</span>
      </div>
      <button class="session-delete-btn" aria-label="Delete conversation" title="Delete conversation">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <line x1="18" y1="6" x2="6" y2="18"></line>
          <line x1="6" y1="6" x2="18" y2="18"></line>
        </svg>
      </button>
    `;

    // Click to select session
    item.addEventListener('click', (e) => {
      if (e.target.closest('.session-delete-btn')) return;
      if (activeSessionId === sess.id) {
        closeMobileSidebar();
        return;
      }
      activeSessionId = sess.id;
      localStorage.setItem(ACTIVE_SESS_KEY, activeSessionId);
      renderSidebarSessions();
      loadActiveConversation();
      closeMobileSidebar();
    });

    // Delete session
    const delBtn = item.querySelector('.session-delete-btn');
    delBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      deleteSession(sess.id);
    });

    $sessionList.appendChild(item);
  });
}

function onNewChat() {
  if (isLoading) return;
  const newSession = createNewSessionObject('New Conversation');
  sessions.unshift(newSession);
  activeSessionId = newSession.id;
  localStorage.setItem(ACTIVE_SESS_KEY, activeSessionId);
  saveSessions();
  renderSidebarSessions();
  loadActiveConversation();
  closeMobileSidebar();
  $input.focus();
}

function deleteSession(id) {
  if (isLoading && id === activeSessionId) return;
  sessions = sessions.filter(s => s.id !== id);
  if (sessions.length === 0) {
    const fresh = createNewSessionObject('New Conversation');
    sessions.push(fresh);
    activeSessionId = fresh.id;
  } else if (activeSessionId === id) {
    activeSessionId = sessions[0].id;
  }
  localStorage.setItem(ACTIVE_SESS_KEY, activeSessionId);
  saveSessions();
  renderSidebarSessions();
  loadActiveConversation();
}

function onClearAll() {
  if (isLoading) return;
  if (!confirm('Are you sure you want to delete all conversation history?')) return;
  sessions = [createNewSessionObject('New Conversation')];
  activeSessionId = sessions[0].id;
  localStorage.setItem(ACTIVE_SESS_KEY, activeSessionId);
  feedbackStore = {};
  saveFeedback();
  saveSessions();
  renderSidebarSessions();
  loadActiveConversation();
  showToast('Conversation history cleared.');
}

function exportActiveConversation() {
  const current = getActiveSession();
  if (!current || current.messages.length === 0) {
    showToast('No messages in this conversation to export.');
    return;
  }

  let mdContent = `# ${current.title}\n`;
  mdContent += `*Exported on ${new Date().toLocaleString()}*\n\n---\n\n`;

  current.messages.forEach(msg => {
    const roleName = msg.role === 'user' ? '### 👤 You' : '### 🤖 VMS Help Assistant';
    mdContent += `${roleName} *(${msg.time})*\n\n${msg.text}\n\n---\n\n`;
  });

  const blob = new Blob([mdContent], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  const safeTitle = current.title.replace(/[^a-z0-9_-]/gi, '_').toLowerCase();
  a.href = url;
  a.download = `vms-chat-${safeTitle || 'conversation'}.md`;
  a.click();
  URL.revokeObjectURL(url);
  showToast('Conversation exported as Markdown.');
}

/* ── Conversation Rendering ───────────────────────────────── */
function loadActiveConversation() {
  $msgList.innerHTML = '';
  const current = getActiveSession();

  if (!current || current.messages.length === 0) {
    renderWelcomeState();
  } else {
    current.messages.forEach(msg => {
      appendMessageToDOM(msg.role, msg.text, msg.id, msg.time, false);
    });
    scrollToBottom();
  }
}

function renderWelcomeState() {
  const ws = document.createElement('div');
  ws.id = 'welcome-state';
  ws.setAttribute('aria-label', 'Welcome screen');
  ws.innerHTML = `
    <div class="welcome-icon" aria-hidden="true">🤖</div>
    <h2>VMS Help Assistant</h2>
    <p>Ask anything about VMS. Answers are retrieved and verified directly from the official knowledge base.</p>
    <div class="starter-chips" role="list" aria-label="Suggested starter questions">
      ${STARTER_QUESTIONS.map(q => `<button class="starter-chip" role="listitem" aria-label="Ask: ${q}">${q}</button>`).join('')}
    </div>
  `;
  $msgList.appendChild(ws);

  // Wire starter chips
  ws.querySelectorAll('.starter-chip').forEach(btn => {
    btn.addEventListener('click', () => {
      $input.value = btn.textContent;
      autoResizeInput();
      $chatForm.requestSubmit();
    });
  });
}

function removeWelcomeState() {
  const ws = document.getElementById('welcome-state');
  if (ws) ws.remove();
}

/* ── Form & Input Handling ────────────────────────────────── */
function onSubmit(e) {
  e.preventDefault();
  const text = $input.value.trim();
  if (!text || isLoading) return;
  sendMessage(text);
}

function onKeydown(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    $chatForm.requestSubmit();
  }
}

function autoResizeInput() {
  $input.style.height = 'auto';
  $input.style.height = Math.min($input.scrollHeight, 160) + 'px';
}

/* ── Send & Receive Pipeline ──────────────────────────────── */
async function sendMessage(text) {
  removeWelcomeState();
  isLoading = true;
  setInputEnabled(false);
  showTyping(true);

  const timeStr = formatTime(new Date());
  const userMsgId = crypto.randomUUID();

  // 1. Add User Message to UI & State
  appendMessageToDOM('user', text, userMsgId, timeStr, true);
  saveMessageToActiveSession('user', text, userMsgId, timeStr);

  $input.value = '';
  autoResizeInput();
  scrollToBottom();

  // Auto-generate conversation title if first message
  const current = getActiveSession();
  if (current && current.messages.length === 1) {
    current.title = text.slice(0, 38).trim() + (text.length > 38 ? '…' : '');
    saveSessions();
    renderSidebarSessions();
  }

  // 2. Fetch from API
  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), TIMEOUT_MS);

    const response = await fetch(API_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, session_id: activeSessionId }),
      signal: controller.signal,
    });

    clearTimeout(timeoutId);

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || `Server responded with error status ${response.status}`);
    }

    const data = await response.json();
    showTyping(false);

    const botMsgId = crypto.randomUUID();
    const botTime = formatTime(new Date());

    appendMessageToDOM('bot', data.answer, botMsgId, botTime, true);
    saveMessageToActiveSession('bot', data.answer, botMsgId, botTime);

  } catch (err) {
    showTyping(false);
    if (err.name === 'AbortError') {
      appendErrorBubble('Request timed out after 35 seconds. Please try again.', text);
    } else {
      appendErrorBubble(`Unable to connect: ${err.message || 'An error occurred'}`, text);
    }
  } finally {
    isLoading = false;
    setInputEnabled(true);
    scrollToBottom();
    $input.focus();
  }
}

function saveMessageToActiveSession(role, text, id, time) {
  const current = getActiveSession();
  if (!current) return;
  current.messages.push({ role, text, id, time });
  current.updated_at = Date.now();
  saveSessions();
}

/* ── DOM Message Builders ─────────────────────────────────── */
function appendMessageToDOM(role, text, msgId, time, animate = true) {
  const row = document.createElement('div');
  row.className = `msg-row ${role}`;
  if (!animate) row.style.animation = 'none';

  row.setAttribute('role', 'article');
  row.setAttribute('aria-label', `${role === 'user' ? 'You' : 'VMS Assistant'}`);

  const avatar = role === 'user' ? '👤' : '🤖';

  row.innerHTML = `
    <div class="msg-avatar" aria-hidden="true">${avatar}</div>
    <div class="msg-content">
      <div class="msg-bubble"></div>
      <div class="msg-time">${time || formatTime(new Date())}</div>
    </div>
  `;

  const bubble = row.querySelector('.msg-bubble');

  if (role === 'user') {
    bubble.textContent = text;
  } else {
    // Render Markdown for assistant
    bubble.innerHTML = renderMarkdown(text);
    enhanceCodeBlocks(bubble);
    enhanceLinks(bubble);
    enhanceProceduralElements(bubble);

    // Extract Grounding Citations if present (e.g., [Page X])
    renderCitationAccordion(bubble, text);

    // Add Action Toolbar (Copy Answer + Feedback)
    const actions = buildActionsToolbar(text, msgId);
    row.querySelector('.msg-content').appendChild(actions);
  }

  $msgList.appendChild(row);
  return row;
}

function appendErrorBubble(message, retryText) {
  const row = document.createElement('div');
  row.className = 'msg-row bot';
  row.setAttribute('role', 'alert');

  row.innerHTML = `
    <div class="msg-avatar" aria-hidden="true">🤖</div>
    <div class="msg-content">
      <div class="msg-bubble error">
        <div>${escapeHtml(message)}</div>
        <button class="retry-btn">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="23 4 23 10 17 10"></polyline>
            <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path>
          </svg>
          Retry Query
        </button>
      </div>
    </div>
  `;

  row.querySelector('.retry-btn').addEventListener('click', () => {
    row.remove();
    sendMessage(retryText);
  });

  $msgList.appendChild(row);
}

/* ── Markdown & Syntax Highlighting ───────────────────────── */
function renderMarkdown(content) {
  if (typeof marked !== 'undefined' && typeof DOMPurify !== 'undefined') {
    try {
      const rawHtml = marked.parse(content);
      return DOMPurify.sanitize(rawHtml, { ADD_ATTR: ['target', 'rel'] });
    } catch {
      return escapeHtml(content);
    }
  }
  return escapeHtml(content);
}

function enhanceLinks(container) {
  container.querySelectorAll('a').forEach(link => {
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener noreferrer');
    if (link.href && link.href.includes('vms.vapstech.com')) {
      link.setAttribute('title', 'Open in VMS web application (new tab)');
      link.classList.add('vms-app-link');
    }
  });
}

function enhanceProceduralElements(container) {
  container.querySelectorAll('p, li').forEach(el => {
    const strong = el.querySelector('strong');
    if (strong) {
      const text = strong.textContent.trim();
      if (/^Step\s+\d+:/i.test(text)) {
        strong.classList.add('step-label');
      } else if (/^Important\s+Note:/i.test(text)) {
        el.classList.add('note-callout');
      }
    }
  });
}

function enhanceCodeBlocks(container) {
  container.querySelectorAll('pre code').forEach((block) => {
    if (typeof hljs !== 'undefined') {
      try {
        hljs.highlightElement(block);
      } catch { /* ignore syntax error */ }
    }

    const pre = block.parentElement;
    if (pre.parentElement && pre.parentElement.classList.contains('code-block-wrapper')) {
      return;
    }

    // Determine language from class
    let lang = 'CODE';
    block.classList.forEach(cls => {
      if (cls.startsWith('language-')) {
        lang = cls.replace('language-', '').toUpperCase();
      }
    });

    const wrapper = document.createElement('div');
    wrapper.className = 'code-block-wrapper';

    const header = document.createElement('div');
    header.className = 'code-header';
    header.innerHTML = `
      <span class="code-lang">${lang}</span>
      <button class="code-copy-btn" title="Copy code snippet">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
        </svg>
        <span>Copy</span>
      </button>
    `;

    pre.parentNode.insertBefore(wrapper, pre);
    wrapper.appendChild(header);
    wrapper.appendChild(pre);

    const copyBtn = header.querySelector('.code-copy-btn');
    copyBtn.addEventListener('click', async () => {
      const codeText = block.textContent;
      try {
        await navigator.clipboard.writeText(codeText);
        copyBtn.classList.add('copied');
        copyBtn.querySelector('span').textContent = 'Copied! ✓';
        setTimeout(() => {
          copyBtn.classList.remove('copied');
          copyBtn.querySelector('span').textContent = 'Copy';
        }, 2000);
      } catch {
        showToast('Unable to copy to clipboard.');
      }
    });
  });
}

function renderCitationAccordion(bubble, rawText) {
  // Check for citation page numbers e.g. [Page 4], [Page 12-14]
  const pageMatches = rawText.match(/\[Page\s+([0-9,\s-]+)\]/gi);
  if (!pageMatches || pageMatches.length === 0) return;

  const pages = [...new Set(pageMatches.map(m => m.replace(/\[|\]/g, '')))];

  const details = document.createElement('details');
  details.className = 'sources-accordion';
  details.innerHTML = `
    <summary>
      <span style="font-size:1rem;">📚</span>
      <span>Referenced Documentation</span>
      ${pages.map(p => `<span class="sources-page-badge">${escapeHtml(p)}</span>`).join('')}
    </summary>
    <div class="sources-content">
      Answer grounded strictly in official VMS documentation matching: ${pages.map(p => `<strong>${escapeHtml(p)}</strong>`).join(', ')}.
    </div>
  `;

  bubble.appendChild(details);
}

function buildActionsToolbar(fullText, msgId) {
  const bar = document.createElement('div');
  bar.className = 'msg-actions';

  // 1. Copy Answer Button
  const copyBtn = document.createElement('button');
  copyBtn.className = 'action-btn';
  copyBtn.title = 'Copy response to clipboard';
  copyBtn.innerHTML = `
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect>
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
    </svg>
    <span>Copy</span>
  `;

  copyBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(fullText);
      showToast('Answer copied to clipboard.');
    } catch {
      showToast('Could not copy answer.');
    }
  });

  bar.appendChild(copyBtn);

  // 2. Thumbs Up / Down Feedback
  const upBtn = document.createElement('button');
  upBtn.className = 'feedback-btn';
  upBtn.title = 'Helpful response';
  upBtn.textContent = '👍';

  const downBtn = document.createElement('button');
  downBtn.className = 'feedback-btn';
  downBtn.title = 'Unhelpful response';
  downBtn.textContent = '👎';

  const existingVote = feedbackStore[msgId];
  if (existingVote === 1) upBtn.classList.add('active', 'up');
  if (existingVote === -1) downBtn.classList.add('active', 'down');

  function handleVote(val, activeBtn, otherBtn) {
    feedbackStore[msgId] = val;
    saveFeedback();
    activeBtn.classList.add('active', val === 1 ? 'up' : 'down');
    otherBtn.classList.remove('active', 'up', 'down');
    showToast(val === 1 ? 'Marked as helpful.' : 'Feedback recorded.');
  }

  upBtn.addEventListener('click', () => handleVote(1, upBtn, downBtn));
  downBtn.addEventListener('click', () => handleVote(-1, downBtn, upBtn));

  bar.appendChild(upBtn);
  bar.appendChild(downBtn);

  return bar;
}

/* ── Feedback Storage ─────────────────────────────────────── */
function loadFeedback() {
  try {
    return JSON.parse(localStorage.getItem(FEEDBACK_KEY) || '{}');
  } catch {
    return {};
  }
}

function saveFeedback() {
  try {
    localStorage.setItem(FEEDBACK_KEY, JSON.stringify(feedbackStore));
  } catch { /* quota ignore */ }
}

/* ── Helpers ──────────────────────────────────────────────── */
function showTyping(visible) {
  $typingRow.classList.toggle('visible', visible);
  $typingRow.setAttribute('aria-hidden', String(!visible));
  if (visible) scrollToBottom();
}

function setInputEnabled(enabled) {
  $input.disabled = !enabled;
  $sendBtn.disabled = !enabled;
}

function scrollToBottom() {
  requestAnimationFrame(() => {
    $msgList.scrollTo({ top: $msgList.scrollHeight, behavior: 'smooth' });
  });
}

function formatTime(date) {
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function showToast(message) {
  const toast = document.createElement('div');
  toast.className = 'toast';
  toast.textContent = message;
  $toastCont.appendChild(toast);
  setTimeout(() => {
    toast.style.transition = 'opacity 0.3s ease';
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 300);
  }, 2600);
}
