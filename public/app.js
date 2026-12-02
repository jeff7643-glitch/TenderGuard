const state = { tenders: [], search: '', page: 1, pageCount: 1, requestId: 0 };

const money = (amount, currency = 'KES') => new Intl.NumberFormat('en-KE', {
  style: 'currency',
  currency,
  maximumFractionDigits: 2,
}).format(Number(amount));

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function getCookie(name) {
  const prefix = `${name}=`;
  const value = document.cookie.split(';').map((part) => part.trim()).find((part) => part.startsWith(prefix));
  return value ? decodeURIComponent(value.slice(prefix.length)) : '';
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.method && options.method !== 'GET') {
    headers.set('X-CSRFToken', getCookie('csrftoken'));
  }
  const response = await fetch(path, { ...options, headers, credentials: 'same-origin' });
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error('The service returned an unexpected response. Please try again later.');
  }
  if (!response.ok) throw new Error(payload.error || 'The request could not be completed.');
  return payload;
}

function signalClass(tender) {
  if (tender.variance_pct === null) return 'none';
  if (tender.variance_pct >= 75) return 'high';
  if (tender.variance_pct >= 25) return 'medium';
  return 'low';
}

function renderTenderRow(tender) {
  const level = signalClass(tender);
  const benchmarkCheck = tender.variance_pct === null
    ? '<span class="status-pill">No benchmark</span>'
    : `<span class="status-pill ${level}">${escapeHtml(tender.review_level)}</span><small class="cell-subtext">${tender.variance_pct > 0 ? '+' : ''}${tender.variance_pct}% · benchmark ${money(tender.benchmark_price, tender.currency)}</small><small class="cell-subtext">${escapeHtml(tender.benchmark_source)} · ${escapeHtml(tender.benchmark_region || 'region not specified')} · ${escapeHtml(tender.benchmark_observed_on)}</small>`;
  const aiCheck = tender.ai_signal
    ? `<small class="ai-review-signal"><span class="status-pill ai">AI review signal</span><span class="cell-subtext">${tender.ai_signal.variance_pct}% above the median of ${tender.ai_signal.comparable_records} matching records across ${tender.ai_signal.comparable_entities} entities.</span></small>`
    : '';
  return `<tr>
    <td><div class="item-cell"><strong>${escapeHtml(tender.item)}</strong><small>${escapeHtml(tender.reference)} · ${escapeHtml(tender.specification || tender.category)}</small></div></td>
    <td class="entity-cell">${escapeHtml(tender.entity)}<small class="cell-subtext">${escapeHtml(tender.county)}</small></td>
    <td class="money-cell">${money(tender.unit_price, tender.currency)}<small class="cell-subtext">per ${escapeHtml(tender.unit)}</small></td>
    <td>${benchmarkCheck}${aiCheck}</td>
    <td><button class="text-button row-report" data-reference="${escapeHtml(tender.reference)}" aria-label="Report a concern about ${escapeHtml(tender.reference)}">Report</button></td>
  </tr>`;
}

function renderComparison(comparisons) {
  const container = document.querySelector('#comparison-content');
  const comparison = comparisons[0];
  if (!comparison) {
    container.innerHTML = '<div class="compare-empty"><span class="compare-empty-icon">↔</span><strong>Comparisons need context</strong><p>More records with matching descriptions and units are needed before prices can be fairly compared.</p></div>';
    return;
  }
  const maxPrice = Math.max(...comparison.records.map((item) => Number(item.unit_price)));
  container.innerHTML = `
    <div class="comparison-callout"><span class="comparison-label">PRICE RANGE · ${escapeHtml(comparison.item.toUpperCase())}</span><strong class="comparison-number">${money(comparison.range, comparison.currency)}</strong></div>
    ${comparison.records.map((item) => `
      <div class="comparison-row"><span>${escapeHtml(item.entity)}</span><strong>${money(item.unit_price, comparison.currency)}</strong>
        <div class="comparison-bar"><span style="width:${Math.max(6, Math.round(Number(item.unit_price) / maxPrice * 100))}%"></span></div>
        <small>${escapeHtml(comparison.specification)} · ${escapeHtml(item.published_on)}</small>
      </div>`).join('')}`;
}

function renderOverview(summary) {
  state.tenders = summary.tenders;
  state.page = summary.page;
  state.pageCount = summary.page_count;
  document.querySelector('#metric-tenders').textContent = summary.tender_count;
  document.querySelector('#metric-signals').textContent = summary.signals_to_review;
  document.querySelector('#metric-ai-signals').textContent = summary.ai_signals_to_review;
  document.querySelector('#metric-entities').textContent = summary.entity_count;
  document.querySelector('#published-count').textContent = `${summary.tender_count} published record${summary.tender_count === 1 ? '' : 's'}`;

  const visible = [...summary.tenders].sort((a, b) => {
    const aSignal = a.variance_pct ?? -Infinity;
    const bSignal = b.variance_pct ?? -Infinity;
    return bSignal - aSignal || b.published_on.localeCompare(a.published_on);
  });
  const rowHost = document.querySelector('#tender-rows');
  rowHost.innerHTML = visible.length
    ? visible.map(renderTenderRow).join('')
    : '<tr><td colspan="5"><div class="empty-state"><strong>No published tender records yet</strong>When authorized source records are imported and approved for publication, they will appear here.</div></td></tr>';

  const referenceSelect = document.querySelector('#report-reference');
  referenceSelect.innerHTML = '<option value="">Not sure / not listed</option>' + summary.tenders.map((tender) =>
    `<option value="${escapeHtml(tender.reference)}">${escapeHtml(tender.reference)} · ${escapeHtml(tender.item)}</option>`
  ).join('');
  renderComparison(summary.comparisons || []);
  renderPagination(summary);
}

function renderPagination(summary) {
  const pagination = document.querySelector('#pagination');
  pagination.hidden = summary.page_count <= 1;
  document.querySelector('#pagination-summary').textContent = `Page ${summary.page} of ${summary.page_count}`;
  document.querySelector('#previous-page').disabled = summary.page <= 1;
  document.querySelector('#next-page').disabled = summary.page >= summary.page_count;
}

function openReport(reference = '') {
  const dialog = document.querySelector('#report-dialog');
  document.querySelector('#report-form').reset();
  document.querySelector('#report-reference').value = reference;
  document.querySelector('#char-count').textContent = '0';
  document.querySelector('#form-error').textContent = '';
  dialog.showModal();
}

document.querySelector('#open-report').addEventListener('click', () => openReport());
document.querySelector('#dialog-close').addEventListener('click', () => document.querySelector('#report-dialog').close());
document.querySelector('#dialog-cancel').addEventListener('click', () => document.querySelector('#report-dialog').close());
document.querySelector('#success-close').addEventListener('click', () => document.querySelector('#success-dialog').close());
let searchTimer;
document.querySelector('#tender-search').addEventListener('input', (event) => {
  state.search = event.target.value;
  state.page = 1;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadApplication, 220);
});
document.querySelector('#previous-page').addEventListener('click', () => {
  if (state.page > 1) {
    state.page -= 1;
    loadApplication();
  }
});
document.querySelector('#next-page').addEventListener('click', () => {
  if (state.page < state.pageCount) {
    state.page += 1;
    loadApplication();
  }
});
document.querySelector('#tender-rows').addEventListener('click', (event) => {
  const button = event.target.closest('.row-report');
  if (button) openReport(button.dataset.reference);
});
document.querySelector('#report-description').addEventListener('input', (event) => {
  document.querySelector('#char-count').textContent = event.target.value.length;
});
document.querySelector('#report-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const submit = document.querySelector('#report-submit');
  const error = document.querySelector('#form-error');
  submit.disabled = true;
  error.textContent = '';
  try {
    const result = await api('/api/reports/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        category: form.get('category'),
        tender_reference: form.get('tender_reference'),
        description: form.get('description'),
      }),
    });
    document.querySelector('#report-dialog').close();
    document.querySelector('#report-receipt').textContent = result.reference;
    document.querySelector('#success-dialog').showModal();
  } catch (requestError) {
    error.textContent = requestError.message;
  } finally {
    submit.disabled = false;
  }
});

async function loadApplication() {
  const requestId = ++state.requestId;
  try {
    const params = new URLSearchParams({ page: String(state.page) });
    if (state.search.trim()) params.set('search', state.search.trim());
    const summary = await api(`/api/dashboard/?${params}`);
    if (requestId !== state.requestId) return;
    renderOverview(summary);
  } catch (error) {
    if (requestId !== state.requestId) return;
    document.querySelector('#tender-rows').innerHTML = `<tr><td colspan="5"><div class="error-panel">Could not load procurement records: ${escapeHtml(error.message)}</div></td></tr>`;
  }
}

loadApplication();
