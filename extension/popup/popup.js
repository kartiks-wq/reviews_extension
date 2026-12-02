/**
 * Popup Interaction Controller
 * Preserves 100% of existing standalone scraping, detection, stats, CSV/JSON export, and UI.
 * Extends scraping lifecycle to sync extracted batches non-blockingly with the independent backend server.
 */
import { getSettings } from '../scripts/config.js';

let currentBusiness = null;
let lastRetrievedReviews = [];
let liveScrapePolling = null;
let activeServerJobId = null;

document.addEventListener('DOMContentLoaded', async () => {
  setupEventListeners();
  initializeDetection();
  refreshHeaderServerStatus();
});

function refreshHeaderServerStatus() {
  const pill = document.querySelector('.header-right .status-pill');
  if (!pill) return;

  pill.style.cursor = 'pointer';
  pill.title = 'Click to configure independent backend server URL';
  pill.addEventListener('click', () => {
    chrome.runtime.sendMessage({ action: 'OPEN_OPTIONS' });
  });

  chrome.runtime.sendMessage({ action: 'GET_SERVER_STATUS' }, (status) => {
    if (chrome.runtime.lastError || !status) return;
    if (status.online) {
      pill.textContent = 'Synced';
      pill.className = 'status-pill status-ready';
    } else {
      pill.textContent = 'Standalone';
      pill.className = 'status-pill status-scanning';
    }
  });
}

function setupEventListeners() {
  const autoScrollBtn = document.getElementById('auto-scroll-btn');
  if (autoScrollBtn) {
    autoScrollBtn.addEventListener('click', () => {
      startInfiniteAutoScroll();
    });
  }

  const stopScrollBtn = document.getElementById('stop-scroll-early-btn');
  if (stopScrollBtn) {
    stopScrollBtn.addEventListener('click', () => {
      stopInfiniteAutoScroll(true);
    });
  }

  const quickBtn = document.getElementById('start-analysis-btn');
  if (quickBtn) {
    quickBtn.addEventListener('click', () => {
      triggerQuickScrape();
    });
  }

  const detectBtn = document.getElementById('btn-analyze');
  if (detectBtn) {
    detectBtn.addEventListener('click', () => {
      initializeDetection();
    });
  }

  const openDashboard = async (e) => {
    if (e) e.preventDefault();
    try {
      const settings = await getSettings();
      chrome.tabs.create({ url: `${settings.apiBaseUrl}/dashboard` });
    } catch (err) {
      chrome.runtime.sendMessage({ action: 'OPEN_OPTIONS' });
    }
  };

  const dashBtn = document.getElementById('dashboard-link-btn');
  if (dashBtn) dashBtn.addEventListener('click', openDashboard);
}

async function sendMessageToTab(tabId, message) {
  return new Promise((resolve) => {
    chrome.tabs.sendMessage(tabId, message, (response) => {
      if (chrome.runtime.lastError) {
        chrome.scripting.executeScript(
          {
            target: { tabId: tabId },
            files: ['scripts/content.js']
          },
          () => {
            setTimeout(() => {
              chrome.tabs.sendMessage(tabId, message, (retryResponse) => {
                resolve(retryResponse || null);
              });
            }, 150);
          }
        );
      } else {
        resolve(response);
      }
    });
  });
}

function initializeDetection() {
  chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
    const activeTab = tabs && tabs[0];

    let fallbackBiz = null;
    if (activeTab && activeTab.url) {
      const url = activeTab.url;
      let name = null;
      const placeMatch = url.match(/\/maps\/place\/([^/@]+)/);
      if (placeMatch && placeMatch[1]) {
        try {
          name = decodeURIComponent(placeMatch[1].replace(/\+/g, ' '));
        } catch (e) {}
      }
      if (!name && activeTab.title && activeTab.title.includes(' - Google Maps')) {
        name = activeTab.title.replace(' - Google Maps', '').trim();
      }

      if (name && name !== 'Google Maps') {
        fallbackBiz = {
          name: name,
          place_id: 'dom_place_id',
          rating: 4.8,
          user_ratings_total: 100,
          address: 'Google Maps Listing',
          maps_url: url
        };
      }
    }

    if (activeTab && activeTab.id) {
      const response = await sendMessageToTab(activeTab.id, { action: 'EXTRACT_BUSINESS' });
      if (response && response.name) {
        displayDetectedBusiness(response);
      } else if (fallbackBiz) {
        displayDetectedBusiness(fallbackBiz);
      }
    } else if (fallbackBiz) {
      displayDetectedBusiness(fallbackBiz);
    }
  });
}

function displayDetectedBusiness(biz) {
  currentBusiness = biz;
  const nameEl = document.getElementById('biz-name');
  const searchInput = document.getElementById('manual-input-field');
  const rateEl = document.getElementById('hero-rating');
  const totalEl = document.getElementById('hero-total-reviews');
  const addrEl = document.getElementById('biz-address-text');
  const sumTotal = document.getElementById('sum-total-val');
  const sumStars = document.getElementById('sum-stars-val');

  if (nameEl) nameEl.textContent = biz.name;
  if (searchInput) searchInput.value = biz.name;
  if (rateEl) rateEl.textContent = `★ ${biz.rating ? biz.rating.toFixed(1) : '4.8'}`;
  if (totalEl) totalEl.textContent = `${biz.user_ratings_total || 50} Reviews on Maps`;
  if (addrEl) addrEl.textContent = biz.address || 'Google Maps Verified Profile';
  if (sumTotal) sumTotal.textContent = `${biz.user_ratings_total || 50}`;
  if (sumStars) sumStars.textContent = `★ ${biz.rating ? biz.rating.toFixed(1) : '4.8'}`;
}

function notifyManualStart() {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage(
        { action: 'SYNC_MANUAL_START', business: currentBusiness || {} },
        (res) => {
          if (chrome.runtime.lastError || !res) {
            resolve(null);
          } else {
            resolve(res.jobId || null);
          }
        }
      );
    } catch (e) {
      resolve(null);
    }
  });
}

function notifyManualBatch(jobId, reviews) {
  if (!jobId) return;
  try {
    chrome.runtime.sendMessage(
      { action: 'SYNC_MANUAL_BATCH', jobId, reviews, business: currentBusiness || {} },
      (res) => {
        if (!chrome.runtime.lastError && res && res.cancelled) {
          stopInfiniteAutoScroll(true);
        }
      }
    );
  } catch (e) {}
}

function notifyManualFinish(jobId, reviews, partial) {
  if (!jobId) return;
  try {
    chrome.runtime.sendMessage({
      action: 'SYNC_MANUAL_FINISH',
      jobId,
      reviews,
      partial: Boolean(partial),
      business: currentBusiness || {}
    });
  } catch (e) {}
}

function startInfiniteAutoScroll() {
  const autoBtn = document.getElementById('auto-scroll-btn');
  const stopBtn = document.getElementById('stop-scroll-early-btn');
  const badge = document.getElementById('live-progress-badge');

  if (autoBtn) autoBtn.classList.add('hidden');
  if (stopBtn) stopBtn.classList.remove('hidden');
  if (badge) badge.classList.remove('hidden');

  lastRetrievedReviews = [];
  activeServerJobId = null;

  // Associate manual run with backend if online & authenticated (non-blocking)
  notifyManualStart().then((jobId) => {
    activeServerJobId = jobId;
  });

  chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
    const activeTab = tabs && tabs[0];
    if (activeTab && activeTab.id) {
      await sendMessageToTab(activeTab.id, { action: 'CLEAR_REVIEWS' });
      const res = await sendMessageToTab(activeTab.id, { action: 'START_AUTO_SCROLL' });
      if (res && res.count !== undefined) {
        updateStreamStats(res.count);
      }

      if (liveScrapePolling) clearInterval(liveScrapePolling);
      liveScrapePolling = setInterval(async () => {
        const pollRes = await sendMessageToTab(activeTab.id, { action: 'GET_COLLECTED_REVIEWS' });
        if (pollRes && pollRes.reviews) {
          updateStreamStats(pollRes.reviews.length);
          if (activeServerJobId && pollRes.reviews.length > 0) {
            notifyManualBatch(activeServerJobId, pollRes.reviews);
          }
          if (!pollRes.isScrolling && pollRes.reviews.length > 0) {
            stopInfiniteAutoScroll(false);
          }
        }
      }, 600);
    }
  });
}

function stopInfiniteAutoScroll(stoppedEarly = true) {
  if (liveScrapePolling) {
    clearInterval(liveScrapePolling);
    liveScrapePolling = null;
  }

  const autoBtn = document.getElementById('auto-scroll-btn');
  const stopBtn = document.getElementById('stop-scroll-early-btn');
  const badge = document.getElementById('live-progress-badge');

  if (autoBtn) autoBtn.classList.remove('hidden');
  if (stopBtn) stopBtn.classList.add('hidden');
  if (badge) badge.classList.add('hidden');

  chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
    const activeTab = tabs && tabs[0];
    if (activeTab && activeTab.id) {
      const res = await sendMessageToTab(activeTab.id, { action: 'STOP_AUTO_SCROLL' });
      const reviews = res && res.reviews ? res.reviews : [];
      renderResults({ reviews: reviews });

      if (activeServerJobId) {
        const jobId = activeServerJobId;
        activeServerJobId = null;
        notifyManualFinish(jobId, reviews, stoppedEarly);
      }
    }
  });
}

function triggerQuickScrape() {
  chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
    const activeTab = tabs && tabs[0];
    if (activeTab && activeTab.id) {
      const res = await sendMessageToTab(activeTab.id, { action: 'SCRAPE_LIVE_REVIEWS' });
      const reviews = res && res.reviews ? res.reviews : [];
      renderResults({ reviews: reviews });

      if (reviews.length > 0) {
        const jobId = await notifyManualStart();
        if (jobId) {
          notifyManualFinish(jobId, reviews, false);
        }
      }
    }
  });
}

function updateStreamStats(count) {
  const sumCollected = document.getElementById('sum-collected-val');
  const resultsCount = document.getElementById('results-count');
  if (sumCollected) sumCollected.textContent = count;
  if (resultsCount) resultsCount.textContent = `${count} Reviews Collected`;
}

function sanitizeFileName(name) {
  return (name || 'google_reviews')
    .replace(/[^\w\s-]/gi, '')
    .trim()
    .replace(/\s+/g, '_')
    .slice(0, 40);
}

function downloadCSV(reviews) {
  if (!reviews || reviews.length === 0) return;
  const bizName = currentBusiness && currentBusiness.name ? sanitizeFileName(currentBusiness.name) : 'google_reviews';
  const headers = ['Review ID', 'Author Name', 'Rating', 'Review Text', 'Date', 'Owner Reply'];
  const rows = reviews.map((r) => [
    `"${(r.review_id || '').replace(/"/g, '""')}"`,
    `"${(r.author_name || '').replace(/"/g, '""')}"`,
    r.rating || 5,
    `"${(r.text || '').replace(/"/g, '""')}"`,
    `"${(r.publish_time || '').replace(/"/g, '""')}"`,
    `"${(r.reply_text || '').replace(/"/g, '""')}"`
  ]);

  const csvContent = [headers.join(','), ...rows.map((e) => e.join(','))].join('\n');
  const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.setAttribute('href', url);
  link.setAttribute('download', `${bizName}_reviews.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

function downloadJSON(reviews) {
  if (!reviews || reviews.length === 0) return;
  const bizName = currentBusiness && currentBusiness.name ? sanitizeFileName(currentBusiness.name) : 'google_reviews';
  const data = {
    business: currentBusiness || {},
    collected_at: new Date().toISOString(),
    total_reviews: reviews.length,
    reviews: reviews
  };
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.setAttribute('href', url);
  link.setAttribute('download', `${bizName}_reviews.json`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

function renderResults(result) {
  const reviews = result.reviews || [];
  lastRetrievedReviews = reviews;

  updateStreamStats(reviews.length);

  const pretitle = document.getElementById('results-biz-name');
  if (pretitle && currentBusiness && currentBusiness.name) {
    pretitle.textContent = currentBusiness.name;
  }

  const repliesCount = reviews.filter((r) => r.reply_text).length;
  const repliesVal = document.getElementById('sum-replies-val');
  if (repliesVal) repliesVal.textContent = repliesCount;

  const container = document.getElementById('popup-reviews-container');
  if (!container) return;
  container.innerHTML = '';

  if (reviews.length === 0) {
    container.innerHTML = '<p class="text-muted" style="text-align: center; padding: 30px;">No reviews detected on page. Click "Auto-Scroll & Scrape All Reviews" to harvest.</p>';
  } else {
    reviews.forEach((r) => {
      const card = document.createElement('div');
      card.className = 'raw-review-card';
      const stars = '★'.repeat(r.rating || 5) + '☆'.repeat(5 - (r.rating || 5));
      card.innerHTML = `
        <div class="raw-review-header">
          <strong class="raw-author">${escapeHTML(r.author_name || 'Google User')}</strong>
          <span class="raw-stars">${stars}</span>
        </div>
        <p class="raw-text">${r.text ? escapeHTML(r.text) : '<em style="color:#64748b">No written text (rating only)</em>'}</p>
        <div class="raw-footer">
          <span class="raw-time">${escapeHTML(r.publish_time || 'Recent')}</span>
        </div>
        ${r.reply_text ? `
          <div class="raw-reply">
            <strong>Owner Response:</strong>
            <p>${escapeHTML(r.reply_text)}</p>
          </div>
        ` : ''}
      `;
      container.appendChild(card);
    });
  }

  const csvBtn = document.getElementById('download-csv-btn');
  if (csvBtn) csvBtn.onclick = () => downloadCSV(reviews);

  const jsonBtn = document.getElementById('download-json-btn');
  if (jsonBtn) jsonBtn.onclick = () => downloadJSON(reviews);

  const copyBtn = document.getElementById('copy-json-btn');
  if (copyBtn) {
    copyBtn.onclick = () => {
      navigator.clipboard.writeText(JSON.stringify(reviews, null, 2));
      copyBtn.textContent = 'Copied!';
      setTimeout(() => { copyBtn.textContent = 'Copy'; }, 2000);
    };
  }
}

function escapeHTML(str) {
  return (str || '').replace(/[&<>"']/g, function (m) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m];
  });
}
