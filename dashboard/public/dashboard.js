/**
 * Rankyfy Dashboard Controller
 * Connects with backend APIs to render review metrics, aspect breakdown,
 * keywords, recommendations, and manage reviews/replies.
 */

const API_BASE = window.location.origin;
const DEMO_API_KEY = "rfy_live_demo_key_778899";

let currentBusinessData = null;
let currentReviews = [];

document.addEventListener('DOMContentLoaded', async () => {
  setupNavigation();
  await loadDefaultBusinessAnalysis();
  await loadQueuedJobs();

  // Poll job status every 3 seconds
  setInterval(loadQueuedJobs, 3000);

  document.getElementById('btn-dispatch-job').addEventListener('click', async () => {
    await dispatchNewBackgroundJob();
  });

  document.getElementById('btn-refresh-jobs').addEventListener('click', async () => {
    await loadQueuedJobs();
  });

  document.getElementById('trigger-sample-analysis').addEventListener('click', async () => {
    await triggerNewSampleJob();
  });

  document.getElementById('filter-sentiment').addEventListener('change', (e) => {
    filterReviews(e.target.value);
  });
});

async function dispatchNewBackgroundJob() {
  const bizInput = document.getElementById('job-business-input');
  const limitSelect = document.getElementById('job-limit-select');
  const dispatchBtn = document.getElementById('btn-dispatch-job');

  const bizName = (bizInput.value || '').trim() || 'Google Maps Business';
  const maxReviews = parseInt(limitSelect.value, 10);

  dispatchBtn.disabled = true;
  dispatchBtn.textContent = 'Queueing...';

  try {
    const res = await fetch(`${API_BASE}/api/scrape/jobs`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Rankyfy-API-Key': DEMO_API_KEY
      },
      body: JSON.stringify({
        business_name: bizName,
        maps_url: bizName.startsWith('http') ? bizName : '',
        max_reviews: maxReviews
      })
    });

    const data = await res.json();
    if (data.status === 'success') {
      bizInput.value = '';
      await loadQueuedJobs();
    }
  } catch (err) {
    console.error('Job dispatch error:', err);
  } finally {
    dispatchBtn.disabled = false;
    dispatchBtn.textContent = 'Dispatch Job';
  }
}

async function loadQueuedJobs() {
  const container = document.getElementById('jobs-list');
  if (!container) return;

  try {
    const res = await fetch(`${API_BASE}/api/scrape/jobs`, {
      headers: { 'X-Rankyfy-API-Key': DEMO_API_KEY }
    });
    const data = await res.json();
    const jobs = data.jobs || [];

    if (jobs.length === 0) {
      container.innerHTML = '<p class="text-muted" style="font-size: 12px; padding: 8px 0;">No background jobs queued. Enter a business above to trigger a scraping worker.</p>';
      return;
    }

    container.innerHTML = '';
    jobs.forEach(job => {
      const row = document.createElement('div');
      row.style.display = 'flex';
      row.style.justifyContent = 'space-between';
      row.style.alignItems = 'center';
      row.style.background = '#141d2f';
      row.style.padding = '10px 14px';
      row.style.borderRadius = '8px';
      row.style.border = '1px solid #233350';

      const isDone = job.status === 'completed';
      const isFailed = job.status === 'failed';
      const statusColor = isDone ? 'var(--green)' : (isFailed ? 'var(--red)' : '#38bdf8');
      const engineLabel = 'Chrome Extension Worker';

      const result = job.result || {};
      const downloadCSV = result.csv_download_url;
      const downloadJSON = result.json_download_url;

      row.innerHTML = `
        <div style="display: flex; align-items: center; gap: 12px;">
          <div>
            <strong style="font-size: 13px; color: #ffffff;">${escapeHTML(result.business_name || job.mode || 'Scrape Task')}</strong>
            <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">
              <span style="color: ${statusColor}; font-weight: 700;">● ${job.status.toUpperCase()}</span> 
              (${job.progress || 0}%) • <span style="color: #60a5fa;">${engineLabel}</span> • ${job.created_at || 'Recent'}
            </div>
          </div>
        </div>

        <div style="display: flex; gap: 8px;">
          ${downloadCSV ? `
            <a href="${downloadCSV}" download class="btn" style="background: rgba(16,185,129,0.15); border: 1px solid rgba(16,185,129,0.3); color: #34d399; font-size: 11px; padding: 5px 10px;">
              Download CSV
            </a>
          ` : ''}
          ${downloadJSON ? `
            <a href="${downloadJSON}" download class="btn" style="background: rgba(59,130,246,0.15); border: 1px solid rgba(59,130,246,0.3); color: #60a5fa; font-size: 11px; padding: 5px 10px;">
              Download JSON
            </a>
          ` : ''}
          ${!isDone && !isFailed ? `
            <span style="font-size: 11px; color: #38bdf8; display: flex; align-items: center; gap: 4px;">
              Worker Active...
            </span>
          ` : ''}
        </div>
      `;

      container.appendChild(row);
    });
  } catch (err) {
    console.error('Error fetching jobs queue:', err);
  }
}

function escapeHTML(str) {
  return (str || '').replace(/[&<>"']/g, function(m) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m];
  });
}

function setupNavigation() {
  const navItems = document.querySelectorAll('.nav-item');
  navItems.forEach(item => {
    item.addEventListener('click', (e) => {
      e.preventDefault();
      navItems.forEach(n => n.classList.remove('active'));
      item.classList.add('active');
    });
  });
}

async function loadDefaultBusinessAnalysis() {
  try {
    // 1. Fetch businesses for user
    const res = await fetch(`${API_BASE}/api/businesses`, {
      headers: { 'X-Rankyfy-API-Key': DEMO_API_KEY }
    });
    const data = await res.json();
    
    if (data.businesses && data.businesses.length > 0) {
      const bizId = data.businesses[0].id;
      await fetchBusinessDetails(bizId);
    } else {
      // Trigger a default analysis job so the user immediately sees live data
      await triggerNewSampleJob();
    }
  } catch (err) {
    console.error('Error fetching dashboard business data:', err);
  }
}

async function triggerNewSampleJob() {
  try {
    const startRes = await fetch(`${API_BASE}/api/analysis/start`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Rankyfy-API-Key': DEMO_API_KEY
      },
      body: JSON.stringify({
        mode: 'public',
        business: {
          name: "Blue Harbor Bistro & Grill",
          place_id: "ChIJN1t_tDeuEmsRUsoyG83frY4",
          rating: 4.6,
          user_ratings_total: 348,
          address: "742 Evergreen Terrace, Suite 100, Metropolis",
          maps_url: "https://www.google.com/maps/place/?q=place_id:ChIJN1t_tDeuEmsRUsoyG83frY4"
        }
      })
    });

    const jobData = await startRes.json();
    if (jobData.job_id) {
      // Poll job until complete
      const poll = setInterval(async () => {
        const checkRes = await fetch(`${API_BASE}/api/analysis/jobs/${jobData.job_id}`, {
          headers: { 'X-Rankyfy-API-Key': DEMO_API_KEY }
        });
        const statusData = await checkRes.json();
        if (statusData.job && statusData.job.status === 'completed') {
          clearInterval(poll);
          const result = statusData.job.result;
          renderDashboardData(result.business, result.analysis, result.reviews);
        }
      }, 500);
    }
  } catch (e) {
    console.error('Sample analysis trigger failed:', e);
  }
}

async function fetchBusinessDetails(businessId) {
  const res = await fetch(`${API_BASE}/api/businesses/${businessId}`, {
    headers: { 'X-Rankyfy-API-Key': DEMO_API_KEY }
  });
  const data = await res.json();
  if (data.status === 'success') {
    renderDashboardData(data.business, data.analysis, data.reviews);
  }
}

function renderDashboardData(business, analysis, reviews) {
  currentBusinessData = business;
  currentReviews = reviews || [];

  // 1. Header Banner
  document.getElementById('dash-biz-name').textContent = business.name || 'Business Name';
  document.getElementById('dash-biz-address').textContent = business.address || 'Address on file';
  document.getElementById('dash-biz-rating').textContent = (business.rating || 4.5).toFixed(1);
  document.getElementById('dash-biz-total-reviews').textContent = business.user_ratings_total || reviews.length;
  document.getElementById('dash-biz-sample-count').textContent = `${reviews.length} reviews`;
  
  if (business.maps_url) {
    document.getElementById('dash-biz-maps-link').href = business.maps_url;
  }

  const sDist = analysis.sentiment_distribution || { positive_percentage: 80, negative_percentage: 10, neutral: 1 };
  document.getElementById('dash-biz-pos-rate').textContent = `${sDist.positive_percentage || 80}%`;

  // Mode badge
  const modeBadge = document.getElementById('dash-biz-mode');
  if (business.mode === 'connected') {
    modeBadge.textContent = 'Mode B: Connected GMB (Full History)';
    modeBadge.className = 'badge badge-primary';
  } else {
    modeBadge.textContent = 'Mode A: Public Places API (Sample)';
    modeBadge.className = 'badge badge-primary';
  }

  // 2. Sentiment Bars
  document.getElementById('bar-pos').style.width = `${sDist.positive_percentage || 80}%`;
  document.getElementById('txt-pos').textContent = `${sDist.positive_percentage || 80}%`;

  const neuPct = Math.round(100 - (sDist.positive_percentage || 80) - (sDist.negative_percentage || 10));
  document.getElementById('bar-neu').style.width = `${neuPct}%`;
  document.getElementById('txt-neu').textContent = `${neuPct}%`;

  document.getElementById('bar-neg').style.width = `${sDist.negative_percentage || 10}%`;
  document.getElementById('txt-neg').textContent = `${sDist.negative_percentage || 10}%`;

  // 3. Star Distribution
  const starsContainer = document.getElementById('stars-breakdown');
  starsContainer.innerHTML = '';
  const rDist = analysis.rating_distribution || { 5: 3, 4: 1, 3: 1, 2: 0, 1: 0 };
  const totalR = Object.values(rDist).reduce((a, b) => a + b, 0) || 1;

  for (let s = 5; s >= 1; s--) {
    const cnt = rDist[s] || 0;
    const pct = Math.round((cnt / totalR) * 100);
    const row = document.createElement('div');
    row.className = 'star-row';
    row.innerHTML = `
      <span class="star-row-label">${s} Stars</span>
      <div class="bar-track">
        <div class="bar-fill bg-yellow" style="width: ${pct}%;"></div>
      </div>
      <span class="bar-pct">${cnt}</span>
    `;
    starsContainer.appendChild(row);
  }

  // 4. Keywords
  const kwContainer = document.getElementById('keywords-container');
  kwContainer.innerHTML = '';
  (analysis.top_keywords || []).forEach(item => {
    const badge = document.createElement('div');
    badge.className = 'kw-badge';
    badge.innerHTML = `<span>${item.keyword}</span><span class="kw-count">${item.count}</span>`;
    kwContainer.appendChild(badge);
  });

  // 5. Aspects
  const aspectsContainer = document.getElementById('aspects-table-container');
  aspectsContainer.innerHTML = '';
  const aspects = analysis.aspect_breakdown || {};
  for (const [key, val] of Object.entries(aspects)) {
    const clean = key.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
    const isPos = (val.positive || 0) >= (val.negative || 0);
    const item = document.createElement('div');
    item.className = `aspect-item ${isPos ? 'pos' : 'neg'}`;
    item.innerHTML = `
      <span class="aspect-name">${clean}</span>
      <div class="aspect-tags">
        <span class="badge" style="background: rgba(16,185,129,0.15); color: #34d399;">+${val.positive || 0} Positive</span>
        <span class="badge" style="background: rgba(239,68,68,0.15); color: #f87171;">-${val.negative || 0} Negative</span>
      </div>
    `;
    aspectsContainer.appendChild(item);
  }

  // 6. Actionable Recommendations
  const recContainer = document.getElementById('recommendations-container');
  recContainer.innerHTML = '';
  (analysis.actionable_recommendations || []).forEach(rec => {
    const div = document.createElement('div');
    div.className = 'rec-item';
    div.innerHTML = `<span>💡</span><div>${rec}</div>`;
    recContainer.appendChild(div);
  });

  // 7. Reply Templates
  const tmplContainer = document.getElementById('reply-templates-container');
  tmplContainer.innerHTML = '';
  (analysis.reply_templates || []).forEach(tmpl => {
    const div = document.createElement('div');
    div.className = 'template-card';
    div.innerHTML = `
      <div class="template-title">${tmpl.type}</div>
      <div class="template-body">"${tmpl.template}"</div>
    `;
    tmplContainer.appendChild(div);
  });

  // 8. Reviews Stream
  renderReviewsList(currentReviews);
}

function renderReviewsList(reviews) {
  const container = document.getElementById('reviews-stream');
  container.innerHTML = '';

  if (!reviews || reviews.length === 0) {
    container.innerHTML = '<p class="text-muted" style="padding: 20px;">No reviews found for this filter criteria.</p>';
    return;
  }

  reviews.forEach(r => {
    const card = document.createElement('div');
    card.className = 'review-card';

    const stars = '★'.repeat(r.rating || 5) + '☆'.repeat(5 - (r.rating || 5));
    const sLabel = r.sentiment_label || 'Positive';
    const sColor = sLabel === 'Positive' ? 'var(--green)' : (sLabel === 'Negative' ? 'var(--red)' : 'var(--yellow)');

    card.innerHTML = `
      <div class="review-top">
        <span class="reviewer-name">${r.author_name || 'Anonymous Customer'}</span>
        <span class="review-stars">${stars}</span>
      </div>
      <p class="review-text">${r.text || '<i>No written comment provided.</i>'}</p>
      <div class="review-meta">
        <span>Sentiment: <strong style="color: ${sColor}">${sLabel}</strong></span>
        <span>${r.publish_time || 'Recent'}</span>
      </div>
      ${r.reply_text ? `
        <div class="review-reply-box">
          <span class="reply-owner-tag">Response from the business owner (${r.reply_time || 'Recent'}):</span>
          <p>${r.reply_text}</p>
        </div>
      ` : ''}
    `;

    container.appendChild(card);
  });
}

function filterReviews(sentiment) {
  if (sentiment === 'all') {
    renderReviewsList(currentReviews);
  } else {
    const filtered = currentReviews.filter(r => r.sentiment_label === sentiment);
    renderReviewsList(filtered);
  }
}
