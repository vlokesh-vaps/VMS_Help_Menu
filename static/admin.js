const state = { config: null, providers: [] };

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function showAlert(message, type = 'success') {
  document.getElementById('alert-area').innerHTML = `<div class="alert alert-${type} alert-dismissible fade show" role="alert">${message}<button type="button" class="btn-close" data-bs-dismiss="alert"></button></div>`;
}

function input(label, name, value, type = 'text') {
  const checked = type === 'checkbox' ? (value ? ' checked' : '') : '';
  const display = type === 'checkbox' ? `<div class="form-check form-switch"><input class="form-check-input" name="${name}" type="checkbox"${checked}><label class="form-check-label">${label}</label></div>` : `<label class="form-label">${label}</label><input class="form-control" name="${name}" type="${type}" value="${String(value ?? '').replaceAll('"', '&quot;')}">`;
  return `<div class="col-md-6">${display}</div>`;
}

function populateDynamicForm(formId, section, labels) {
  const target = document.getElementById(formId);
  target.innerHTML = Object.entries(labels).map(([name, label]) => {
    const value = state.config[section][name];
    const type = typeof value === 'boolean' ? 'checkbox' : (typeof value === 'number' ? 'number' : 'text');
    return input(label, name, value, type);
  }).join('');
}

function populatePrompts() {
  const prompts = state.config.prompts;
  const labels = { system_prompt: 'System prompt', rag_prompt: 'RAG prompt', no_answer_prompt: 'No-answer prompt', greeting_prompt: 'Greeting prompt', context_instructions: 'Context instructions' };
  document.getElementById('prompt-form').innerHTML = Object.entries(labels).map(([name, label]) => `<div class="mb-3"><label class="form-label">${label}</label><textarea class="form-control" name="${name}" maxlength="20000">${prompts[name]}</textarea></div>`).join('') + '<button class="btn btn-primary save-section">Save prompts</button>';
}

function fillForms() {
  const modelForm = document.querySelector('[data-section="models"]');
  Object.entries(state.config.models).forEach(([name, value]) => { const el = modelForm.elements[name]; if (el) el.type === 'checkbox' ? el.checked = value : el.value = value; });
  populatePrompts();
  populateDynamicForm('rag-fields', 'rag', { vector_top_k: 'Vector top-k', bm25_top_k: 'BM25 top-k', final_top_k: 'Final top-k', similarity_threshold: 'Similarity threshold', chunk_size: 'Chunk size', chunk_overlap: 'Chunk overlap', max_context_chars: 'Maximum context characters', retrieval_strategy: 'Retrieval strategy' });
  populateDynamicForm('performance-fields', 'performance', { cache_enabled: 'Cache enabled', semantic_cache_threshold: 'Semantic cache threshold', max_history_messages: 'Maximum history messages', max_history_chars: 'Maximum history characters', max_cache_entries: 'Maximum cache entries', request_timeout: 'Request timeout' });
  populateDynamicForm('guardrail-fields', 'guardrails', { strict_rag_mode: 'Strict RAG mode', allow_general_questions: 'Allow general questions', hallucination_protection: 'Hallucination protection', minimum_retrieval_score: 'Minimum retrieval score', out_of_scope_response: 'Out-of-scope response' });
}

function serialize(form) {
  const result = {};
  Array.from(form.elements).filter(el => el.name).forEach(el => { result[el.name] = el.type === 'checkbox' ? el.checked : (el.type === 'number' ? Number(el.value) : el.value); });
  return result;
}

function renderActive() { document.getElementById('active-config').innerHTML = `<div class="row"><div class="col-md-3"><strong>Model</strong><br>${state.config.models.primary_model}</div><div class="col-md-3"><strong>RAG</strong><br>Vector ${state.config.rag.vector_top_k} / BM25 ${state.config.rag.bm25_top_k} / Final ${state.config.rag.final_top_k}</div><div class="col-md-3"><strong>History</strong><br>${state.config.performance.max_history_messages} messages / ${state.config.performance.max_history_chars} chars</div><div class="col-md-3"><strong>Version</strong><br>${state.config.version}</div></div>`; }

function renderKnowledgeBase(status) {
  const rows = (status.sources || []).map(source => `<div class="d-flex justify-content-between align-items-center border-bottom py-2 gap-3"><span class="text-break"><strong>${source.name}</strong><br><small class="text-muted">${source.type.toUpperCase()} · ${source.id === 'canonical-pdf' ? 'Built-in source' : 'Managed source'}</small></span><span class="d-flex align-items-center gap-2"><label class="form-check form-switch mb-0"><input class="form-check-input kb-toggle" type="checkbox" data-source-id="${source.id}"${source.active ? ' checked' : ''}><span class="form-check-label">${source.active ? 'Active' : 'Inactive'}</span></label><button class="btn btn-sm btn-outline-secondary kb-edit" data-source-id="${source.id}" data-source-name="${source.name}" data-source-type="${source.type}">Edit</button><button class="btn btn-sm btn-outline-danger kb-delete" data-source-id="${source.id}"${source.id === 'canonical-pdf' ? ' disabled title="Deactivate the built-in PDF instead"' : ''}>Delete</button></span></div>`).join('');
  document.getElementById('kb-status').innerHTML = `<div class="mb-2"><strong>${status.active_count}</strong> active of ${status.total_count} sources · Vector database: ${status.vector_db_exists ? 'available' : 'not built'}</div>${rows || '<span class="text-muted">No sources uploaded.</span>'}`;
}

function renderCache(status) { document.getElementById('cache-status').innerHTML = `<strong>${status.entries}</strong> cached responses · limit ${status.max_entries}<br><span class="text-muted">${status.exists ? status.file : 'Cache file does not exist'}</span>`; }
function renderSecurity(status) { document.getElementById('security-status').innerHTML = `<div class="row g-3"><div class="col-md-4"><strong>Authentication</strong><br>${status.auth_mode}</div><div class="col-md-4"><strong>Admin username</strong><br>${status.username_configured ? 'Configured' : 'Not configured'}</div><div class="col-md-4"><strong>Session timeout</strong><br>${Math.round(status.session_ttl_seconds / 60)} minutes</div><div class="col-md-4"><strong>Secure cookie</strong><br>${status.cookie_secure ? 'Enabled' : 'Disabled'}</div></div>`; }

async function loadAll() {
  const [config, providersResponse, kb, cache, security] = await Promise.all([api('/aichat/api/admin/config'), api('/aichat/api/admin/providers'), api('/aichat/api/admin/knowledge-base'), api('/aichat/api/admin/cache'), api('/aichat/api/admin/security')]);
  state.config = config; state.providers = providersResponse.providers || [];
  ['primary_provider', 'fallback_provider'].forEach(name => { const select = document.querySelector(`[name="${name}"]`); select.innerHTML = name === 'fallback_provider' ? '<option value="">None</option>' : ''; state.providers.forEach(p => select.insertAdjacentHTML('beforeend', `<option value="${p.id}">${p.name}</option>`)); select.value = state.config.models[name]; });
  const modelSelect = document.querySelector('[name="primary_model"]'); const primary = state.providers.find(p => p.id === state.config.models.primary_provider); modelSelect.innerHTML = (primary?.models || []).map(m => `<option>${m}</option>`).join(''); modelSelect.value = state.config.models.primary_model;
  fillForms(); renderActive(); renderKnowledgeBase(kb); renderCache(cache); renderSecurity(security); await refreshHealth();
}

async function refreshHealth() { const health = await api('/aichat/api/admin/health'); const cards = Object.entries(health).map(([name, item]) => `<div class="col-md-4 col-xl-2"><div class="card health-card"><div class="card-body"><div class="text-capitalize">${name.replaceAll('_', ' ')}</div><span class="badge text-bg-${item.status === 'healthy' ? 'success' : item.status === 'disabled' ? 'secondary' : 'warning'}">${item.status}</span><small class="d-block text-muted mt-2">${item.detail || ''}</small></div></div></div>`).join(''); document.getElementById('health-cards').innerHTML = cards; document.getElementById('header-status').textContent = Object.values(health).every(x => ['healthy', 'disabled'].includes(x.status)) ? 'System OK' : 'Attention needed'; }

document.addEventListener('click', async event => {
  const link = event.target.closest('a[href^="#"]'); if (link) { event.preventDefault(); const target = link.getAttribute('href'); document.querySelectorAll('.admin-section').forEach(s => s.classList.toggle('d-none', `#${s.id}` !== target)); document.querySelectorAll('.nav-link').forEach(n => n.classList.toggle('active', n.getAttribute('href') === target)); }
  if (event.target.closest('#refresh-btn')) { try { await loadAll(); showAlert('Control Center refreshed.'); } catch (e) { showAlert(e.message, 'danger'); } }
  const save = event.target.closest('.save-section'); if (save) { const form = save.closest('form'); try { state.config = await api('/aichat/api/admin/config', { method: 'PUT', body: JSON.stringify({ [form.dataset.section]: serialize(form) }) }); fillForms(); renderActive(); showAlert('Configuration saved and applied.'); } catch (e) { showAlert(e.message, 'danger'); } }
  if (event.target.closest('#test-btn')) { try { const result = await api('/aichat/api/admin/config/test', { method: 'POST', body: JSON.stringify({ question: document.getElementById('test-question').value }) }); document.getElementById('test-result').textContent = JSON.stringify(result, null, 2); } catch (e) { showAlert(e.message, 'danger'); } }
  if (event.target.closest('#kb-rebuild')) { try { await api('/aichat/api/admin/knowledge-base/rebuild', { method: 'POST' }); showAlert('Knowledge base rebuilt successfully.'); await loadAll(); } catch (e) { showAlert(e.message, 'danger'); } }
  if (event.target.closest('#cache-clear') && confirm('Clear all cached responses?')) { try { await api('/aichat/api/admin/cache', { method: 'DELETE' }); renderCache({ entries: 0, max_entries: state.config?.performance?.max_cache_entries || 200, file: '', exists: false }); showAlert('Response cache cleared.'); } catch (e) { showAlert(e.message, 'danger'); } }
  const toggle = event.target.closest('.kb-toggle'); if (toggle) { try { const form = new FormData(); form.append('active', String(toggle.checked)); renderKnowledgeBase(await fetch(`/aichat/api/admin/knowledge-base/${toggle.dataset.sourceId}`, { method: 'PATCH', body: form }).then(r => r.json())); showAlert('Source status updated. Rebuild to apply the change.'); } catch (e) { showAlert(e.message, 'danger'); } }
  const edit = event.target.closest('.kb-edit'); if (edit) { const name = prompt('Source name:', edit.dataset.sourceName); if (name === null) return; let content = null; try { if (['txt', 'text', 'faq', 'fnq', 'md'].includes(edit.dataset.sourceType)) { const current = await api(`/aichat/api/admin/knowledge-base/${edit.dataset.sourceId}`); content = prompt('Replace text/FAQ content:', current.content || ''); if (content === null) return; } const data = await api(`/aichat/api/admin/knowledge-base/${edit.dataset.sourceId}`, { method: 'PUT', body: JSON.stringify({ name, content }) }); renderKnowledgeBase(data); showAlert('Source updated. Rebuild to apply changes.'); } catch (e) { showAlert(e.message, 'danger'); } }
  const remove = event.target.closest('.kb-delete'); if (remove && confirm('Delete this knowledge-base source?')) { try { renderKnowledgeBase(await api(`/aichat/api/admin/knowledge-base/${remove.dataset.sourceId}`, { method: 'DELETE' })); showAlert('Source deleted. Rebuild to apply changes.'); } catch (e) { showAlert(e.message, 'danger'); } }
});

document.getElementById('kb-upload-form').addEventListener('submit', async event => { event.preventDefault(); const file = document.getElementById('kb-file').files[0]; if (!file) return showAlert('Choose a source file first.', 'warning'); try { const form = new FormData(); form.append('file', file); renderKnowledgeBase(await fetch('/aichat/api/admin/knowledge-base/upload', { method: 'POST', body: form }).then(r => r.json())); showAlert('Source uploaded and activated. Rebuild to apply it.'); } catch (e) { showAlert(e.message, 'danger'); } });
document.getElementById('kb-text-form').addEventListener('submit', async event => { event.preventDefault(); try { const form = new FormData(); form.append('name', document.getElementById('kb-text-name').value || 'admin-content'); form.append('content', document.getElementById('kb-text-content').value); form.append('active', 'true'); renderKnowledgeBase(await fetch('/aichat/api/admin/knowledge-base/text', { method: 'POST', body: form }).then(r => r.json())); event.target.reset(); showAlert('Text source added and activated. Rebuild to apply it.'); } catch (e) { showAlert(e.message, 'danger'); } });

loadAll().catch(error => showAlert(error.message, 'danger'));
