/**
 * Chrome Extension Background Service Worker (Manifest V3)
 * Orchestrates communication between the existing Google Maps review extractor (content.js)
 * and the independent backend server via serverSync.js (No Authentication).
 */
import { getSettings } from './config.js';
import {
  checkServerHealth,
  registerExtension,
  fetchPendingJob,
  createServerJob,
  syncExtractedReviews,
  flushPendingQueueForJob,
  sendProgress,
  completeServerJob,
  failServerJob,
  getQueueStats
} from './serverSync.js';

let isCurrentlyScraping = false;
let isHeartbeatRunning = false;
let activeWorkerTabId = null;
let activeServerJobId = null;

function ensureHeartbeatAlarm() {
  chrome.alarms.create('reviews_collector_heartbeat', { periodInMinutes: 0.5 });
}

chrome.runtime.onInstalled.addListener(() => {
  console.log('[Reviews Collector] Background worker installed.');
  ensureHeartbeatAlarm();
  heartbeatTick();
});

chrome.runtime.onStartup.addListener(() => {
  console.log('[Reviews Collector] Background worker resumed.');
  ensureHeartbeatAlarm();
  heartbeatTick();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'reviews_collector_heartbeat') {
    heartbeatTick();
  }
});

// Wake & register whenever user opens or reloads the backend dashboard tab
chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status === 'complete' && tab && tab.url) {
    try {
      const settings = await getSettings();
      if (tab.url.startsWith(settings.apiBaseUrl)) {
        heartbeatTick();
      }
    } catch (e) {}
  }
});

ensureHeartbeatAlarm();
heartbeatTick();
setInterval(heartbeatTick, 4000);

async function saveActiveWorkerState(state) {
  return new Promise((resolve) => {
    chrome.storage.local.set({ active_worker_job: state }, () => resolve(true));
  });
}

async function getActiveWorkerState() {
  return new Promise((resolve) => {
    chrome.storage.local.get(['active_worker_job'], (res) => resolve(res.active_worker_job || null));
  });
}

async function heartbeatTick() {
  if (isHeartbeatRunning) return;
  isHeartbeatRunning = true;

  try {
    // 1. Resume/flush any pending batches left over from network errors or restarts
    await flushPendingQueueForJob();

    // 2. Register/refresh extension availability directly with backend
    const reg = await registerExtension();
    if (!reg) {
      return;
    }

    // 3. Recover interrupted job if service worker restarted mid-scrape
    if (!isCurrentlyScraping) {
      const saved = await getActiveWorkerState();
      if (saved && saved.job && saved.job.job_id) {
        console.log('[Reviews Collector] Recovering interrupted worker job:', saved.job.job_id);
        await saveActiveWorkerState(null);
        executeServerJob(saved.job, saved.tabId || null);
        return;
      }

      // 4. Otherwise poll for next waiting job
      const job = await fetchPendingJob();
      if (job) {
        console.log('[Reviews Collector] Claimed server job:', job.job_id, job.domain, 'count:', job.requested_count);
        executeServerJob(job);
      }
    }
  } catch (err) {
    console.warn('[Reviews Collector] Heartbeat error:', err && err.message ? err.message : err);
  } finally {
    isHeartbeatRunning = false;
  }
}

async function sendTabMessageSafe(tabId, message, timeoutMs = 12000) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      resolve(val);
    };

    const timer = setTimeout(() => finish(null), timeoutMs);

    chrome.tabs.sendMessage(tabId, message, (res) => {
      if (chrome.runtime.lastError) {
        chrome.scripting.executeScript(
          { target: { tabId }, files: ['scripts/content.js'] },
          () => {
            if (chrome.runtime.lastError) {
              clearTimeout(timer);
              finish(null);
              return;
            }
            setTimeout(() => {
              chrome.tabs.sendMessage(tabId, message, (retryRes) => {
                clearTimeout(timer);
                finish(chrome.runtime.lastError ? null : retryRes);
              });
            }, 250);
          }
        );
      } else {
        clearTimeout(timer);
        finish(res);
      }
    });
  });
}

function waitForTabComplete(tabId, timeoutMs = 15000) {
  return new Promise((resolve) => {
    let resolved = false;
    const finish = (ok) => {
      if (resolved) return;
      resolved = true;
      chrome.tabs.onUpdated.removeListener(onUpdated);
      resolve(ok);
    };

    chrome.tabs.get(tabId, (tab) => {
      if (chrome.runtime.lastError) {
        finish(false);
        return;
      }
      if (tab && tab.status === 'complete') {
        finish(true);
      }
    });

    const onUpdated = (updatedId, changeInfo) => {
      if (updatedId === tabId && changeInfo.status === 'complete') {
        finish(true);
      }
    };

    chrome.tabs.onUpdated.addListener(onUpdated);
    setTimeout(() => finish(true), timeoutMs);
  });
}

chrome.tabs.onRemoved.addListener(async (closedTabId) => {
  if (isCurrentlyScraping && activeWorkerTabId === closedTabId && activeServerJobId) {
    const jobId = activeServerJobId;
    isCurrentlyScraping = false;
    activeWorkerTabId = null;
    activeServerJobId = null;
    await saveActiveWorkerState(null);
    await failServerJob(jobId, 'Worker tab was closed before collection finished.', true);
  }
});

function buildGoogleMapsTargetUrl(job) {
  if (job.maps_url && /^https?:\/\//i.test(job.maps_url)) {
    return job.maps_url;
  }

  let raw = (job.domain || '').trim();
  if (/^https?:\/\//i.test(raw)) {
    try {
      const parsed = new URL(raw);
      const host = (parsed.hostname || '').toLowerCase();
      const path = (parsed.pathname || '').toLowerCase();
      const isGoogleMaps =
        host.startsWith('maps.google.') ||
        host === 'maps.app.goo.gl' ||
        (host === 'goo.gl' && path.startsWith('/maps')) ||
        (host.includes('google.') && path.startsWith('/maps'));

      if (isGoogleMaps) {
        return raw;
      }
      // Normalize regular website URL (e.g. https://www.bebotechnologies.com/ -> bebotechnologies.com)
      raw = host.replace(/^www\./i, '');
    } catch (e) {}
  } else if (/^www\./i.test(raw) && !raw.includes(' ')) {
    raw = raw.replace(/^www\./i, '').split('/')[0];
  }

  return `https://www.google.com/maps/search/${encodeURIComponent(raw)}`;
}

async function executeServerJob(job, existingTabId = null) {
  isCurrentlyScraping = true;
  activeServerJobId = job.job_id;
  let tabId = existingTabId;
  let pollTimer = null;
  let returnToTabId = null;

  const cleanup = async (closeTab = true) => {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    await saveActiveWorkerState(null);
    if (closeTab && tabId) {
      try {
        chrome.tabs.remove(tabId);
      } catch (e) {}
    }
    if (returnToTabId) {
      try {
        chrome.tabs.update(returnToTabId, { active: true });
      } catch (e) {}
    }
    isCurrentlyScraping = false;
    activeWorkerTabId = null;
    activeServerJobId = null;
  };

  try {
    // Remember which tab user is viewing (usually the Dashboard) so we return to it after finishing
    const activeTabs = await new Promise((resolve) => chrome.tabs.query({ active: true, currentWindow: true }, resolve));
    if (activeTabs && activeTabs[0]) {
      returnToTabId = activeTabs[0].id;
    }

    const targetUrl = buildGoogleMapsTargetUrl(job);

    let tab = null;
    if (tabId) {
      tab = await new Promise((resolve) => chrome.tabs.get(tabId, (t) => resolve(chrome.runtime.lastError ? null : t)));
    }
    if (!tab) {
      // Open active tab briefly so Google Maps does not throttle lazy-loading or IntersectionObservers
      tab = await new Promise((resolve) => chrome.tabs.create({ url: targetUrl, active: true }, resolve));
    } else {
      await new Promise((resolve) => chrome.tabs.update(tab.id, { active: true }, resolve));
    }

    if (!tab || !tab.id) {
      await failServerJob(job.job_id, 'Unable to open browser tab for Google Maps.', false);
      await cleanup(false);
      return;
    }

    tabId = tab.id;
    activeWorkerTabId = tabId;
    await saveActiveWorkerState({ job, tabId });

    await waitForTabComplete(tabId, 15000);
    await sendTabMessageSafe(tabId, { action: 'WAIT_FOR_MAPS_READY' }, 10000);
    await new Promise((r) => setTimeout(r, 1200));

    const bizInfo = await sendTabMessageSafe(tabId, { action: 'EXTRACT_BUSINESS' }, 8000);
    if (!bizInfo) {
      await failServerJob(job.job_id, 'Could not connect to Google Maps page content script.', false);
      await cleanup(true);
      return;
    }

    const progInit = await sendProgress(job.job_id, {
      business_name: bizInfo.name,
      business_rating: bizInfo.rating,
      total_on_maps: bizInfo.user_ratings_total,
      maps_url: bizInfo.maps_url,
      collected_count: 0
    });
    if (progInit.cancelled) {
      await cleanup(true);
      return;
    }

    const requestedCount = job.requested_count || 100;
    await sendTabMessageSafe(tabId, { action: 'CLEAR_REVIEWS' }, 5000);

    console.log(`[Reviews Collector] Starting auto-scroll for ${job.job_id} (target: ${requestedCount})...`);
    const startRes = await sendTabMessageSafe(
      tabId,
      { action: 'START_AUTO_SCROLL', maxReviews: requestedCount },
      15000
    );

    if (!startRes || startRes.status === 'error') {
      await failServerJob(job.job_id, (startRes && startRes.message) || 'Failed to start review extraction on page.', false);
      await cleanup(true);
      return;
    }

    let emptyCycles = 0;

    pollTimer = setInterval(async () => {
      if (!isCurrentlyScraping || activeServerJobId !== job.job_id) {
        clearInterval(pollTimer);
        return;
      }

      const res = await sendTabMessageSafe(tabId, { action: 'GET_COLLECTED_REVIEWS' }, 8000);
      if (!res) {
        emptyCycles++;
        if (emptyCycles > 15) {
          await cleanup(true);
          await failServerJob(job.job_id, 'Lost connection to Google Maps worker tab.', true);
        }
        return;
      }
      emptyCycles = 0;

      const reviews = Array.isArray(res.reviews) ? res.reviews : [];

      const syncRes = await syncExtractedReviews(job.job_id, reviews, requestedCount);
      if (syncRes.cancelled) {
        await sendTabMessageSafe(tabId, { action: 'STOP_AUTO_SCROLL' }, 5000);
        await cleanup(true);
        return;
      }

      const progRes = await sendProgress(job.job_id, {
        collected_count: Math.min(reviews.length, requestedCount),
        business_name: bizInfo.name
      });
      if (progRes.cancelled) {
        await sendTabMessageSafe(tabId, { action: 'STOP_AUTO_SCROLL' }, 5000);
        await cleanup(true);
        return;
      }

      if (reviews.length >= requestedCount || !res.isScrolling) {
        clearInterval(pollTimer);
        pollTimer = null;

        const stopRes = await sendTabMessageSafe(tabId, { action: 'STOP_AUTO_SCROLL' }, 6000);
        const finalReviews = (stopRes && Array.isArray(stopRes.reviews) ? stopRes.reviews : reviews).slice(0, requestedCount);

        await syncExtractedReviews(job.job_id, finalReviews, requestedCount);

        if (finalReviews.length === 0) {
          await failServerJob(job.job_id, 'No matching business or reviews found on Google Maps.', false);
        } else {
          await completeServerJob(job.job_id, finalReviews.length, false, bizInfo.name);
        }

        console.log(`[Reviews Collector] Job ${job.job_id} finished with ${finalReviews.length} reviews.`);
        await cleanup(true);
      }
    }, 900);
  } catch (err) {
    await cleanup(true);
    await failServerJob(job.job_id, err.message || 'Unexpected worker failure.', true);
  }
}

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request.action === 'PING') {
    sendResponse({ status: 'PONG', timestamp: Date.now() });
    return true;
  }

  if (request.action === 'GET_SERVER_STATUS') {
    (async () => {
      const settings = await getSettings();
      const online = await checkServerHealth();
      if (online) {
        heartbeatTick();
      }
      const queueStats = await getQueueStats();
      sendResponse({
        online,
        apiBaseUrl: settings.apiBaseUrl,
        instanceId: settings.instanceId,
        pendingBatchCount: queueStats.pendingBatchCount
      });
    })();
    return true;
  }

  if (request.action === 'FLUSH_PENDING_QUEUE') {
    flushPendingQueueForJob().then(sendResponse).catch((err) => {
      sendResponse({ flushedCount: 0, error: err.message });
    });
    return true;
  }

  if (request.action === 'OPEN_OPTIONS') {
    chrome.runtime.openOptionsPage();
    sendResponse({ ok: true });
    return true;
  }

  if (request.action === 'SYNC_MANUAL_START') {
    (async () => {
      const biz = request.business || {};
      const reqCount = biz.user_ratings_total && biz.user_ratings_total > 0 ? biz.user_ratings_total : 100;
      const job = await createServerJob({
        domain: biz.name || biz.maps_url || 'Google Maps Business',
        maps_url: biz.maps_url || '',
        business_name: biz.name || 'Google Maps Business',
        requested_count: reqCount,
        source: 'extension_manual'
      });
      sendResponse({ synced: Boolean(job), jobId: job ? job.job_id : null });
    })().catch(() => sendResponse({ synced: false, jobId: null }));
    return true;
  }

  if (request.action === 'SYNC_MANUAL_BATCH') {
    (async () => {
      const { jobId, reviews, business } = request;
      if (!jobId) {
        sendResponse({ ok: false });
        return;
      }
      const syncRes = await syncExtractedReviews(jobId, reviews || []);
      const progRes = await sendProgress(jobId, {
        collected_count: (reviews || []).length,
        business_name: business && business.name ? business.name : undefined
      });
      sendResponse({
        ok: true,
        cancelled: Boolean(syncRes.cancelled || progRes.cancelled)
      });
    })().catch(() => sendResponse({ ok: false, cancelled: false }));
    return true;
  }

  if (request.action === 'SYNC_MANUAL_FINISH') {
    (async () => {
      const { jobId, reviews, partial, business } = request;
      if (!jobId) {
        sendResponse({ ok: false });
        return;
      }
      const list = Array.isArray(reviews) ? reviews : [];
      await syncExtractedReviews(jobId, list);
      if (list.length === 0) {
        await failServerJob(jobId, 'No reviews collected.', false);
      } else {
        await completeServerJob(jobId, list.length, Boolean(partial), business && business.name ? business.name : null);
      }
      sendResponse({ ok: true });
    })().catch(() => sendResponse({ ok: false }));
    return true;
  }
});
