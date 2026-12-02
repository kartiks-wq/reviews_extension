/**
 * Modular Server Communication & Batch Synchronization Client (No Authentication)
 *
 * Receives extracted review arrays from existing content script extraction functions,
 * chunks them into configurable idempotent batches, persists pending batches across
 * service worker restarts, retries transient failures, and syncs job lifecycle.
 */
import { CONFIG, getSettings, setSettings } from './config.js';

let flushInProgress = false;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function getStorageValue(key, fallback) {
  return new Promise((resolve) => {
    chrome.storage.local.get([key], (res) => {
      resolve(res[key] !== undefined ? res[key] : fallback);
    });
  });
}

async function setStorageValue(key, value) {
  return setSettings({ [key]: value });
}

export async function checkServerHealth() {
  try {
    const settings = await getSettings();
    const res = await fetch(`${settings.apiBaseUrl}/api/health`, { method: 'GET' });
    return res.ok;
  } catch (e) {
    return false;
  }
}

/**
 * HTTP request with exponential retry on transient network/5xx errors.
 */
export async function serverFetch(path, options = {}, { retries = 2, extraHeaders = {} } = {}) {
  let attempt = 0;

  while (attempt <= retries) {
    const settings = await getSettings();
    const headers = {
      'Content-Type': 'application/json',
      ...extraHeaders
    };

    try {
      const res = await fetch(`${settings.apiBaseUrl}${path}`, {
        method: options.method || 'GET',
        headers,
        body: options.body
      });

      const data = await res.json().catch(() => ({}));

      if (res.status >= 500 && attempt < retries) {
        await sleep(500 * Math.pow(2, attempt));
        attempt++;
        continue;
      }

      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      if (attempt < retries) {
        await sleep(500 * Math.pow(2, attempt));
        attempt++;
        continue;
      }
      return { ok: false, status: 0, data: { success: false, error: 'network_error', message: err.message } };
    }
  }

  return { ok: false, status: 0, data: { success: false, error: 'retry_exhausted' } };
}

export async function registerExtension() {
  const settings = await getSettings();
  const manifest = chrome.runtime.getManifest();
  const res = await serverFetch('/api/extension/register', {
    method: 'POST',
    body: JSON.stringify({
      instance_id: settings.instanceId,
      extension_version: manifest.version || '1.0.0'
    })
  });
  return res.ok ? res.data : null;
}

export async function fetchPendingJob() {
  const settings = await getSettings();
  const query = `claim=true&instance_id=${encodeURIComponent(settings.instanceId)}`;
  const res = await serverFetch(`/api/reviews/jobs/pending?${query}`);
  if (res.ok && res.data && res.data.claimed && Array.isArray(res.data.jobs) && res.data.jobs.length > 0) {
    return res.data.jobs[0];
  }
  return null;
}

export async function createServerJob({ domain, maps_url, business_name, requested_count, source = 'extension_manual' }) {
  const settings = await getSettings();
  const res = await serverFetch('/api/reviews/create-job', {
    method: 'POST',
    body: JSON.stringify({
      domain,
      maps_url,
      business_name,
      requested_count,
      source,
      instance_id: settings.instanceId
    })
  });
  return res.ok && res.data && res.data.success ? res.data : null;
}

/**
 * Receives extracted review objects from existing content script functions,
 * identifies unsent reviews for this job, splits into configurable batches with idempotency keys,
 * persists batches to storage before upload, and flushes to backend.
 */
export async function syncExtractedReviews(jobId, allExtractedReviews, maxCount = null) {
  if (!jobId || !Array.isArray(allExtractedReviews)) {
    return { cancelled: false, flushedCount: 0 };
  }

  const settings = await getSettings();
  const capped = maxCount ? allExtractedReviews.slice(0, maxCount) : allExtractedReviews;
  const syncStates = await getStorageValue(CONFIG.STORAGE_KEYS.JOB_SYNC_STATE, {});
  const state = syncStates[jobId] || { sentIds: [], nextBatchNumber: 1 };
  const sentSet = new Set(state.sentIds);

  const unsent = capped.filter((r) => r && r.review_id && !sentSet.has(r.review_id));
  if (unsent.length === 0) {
    return await flushPendingQueueForJob(jobId);
  }

  const queue = await getStorageValue(CONFIG.STORAGE_KEYS.PENDING_UPLOAD_QUEUE, []);
  let batchNum = state.nextBatchNumber;
  const batchSize = settings.batchSize || 20;

  for (let i = 0; i < unsent.length; i += batchSize) {
    const chunk = unsent.slice(i, i + batchSize);
    chunk.forEach((r) => sentSet.add(r.review_id));
    queue.push({
      job_id: jobId,
      batch_number: batchNum,
      idempotency_key: `${jobId}_batch_${batchNum}`,
      reviews: chunk,
      collected_count: sentSet.size
    });
    batchNum++;
  }

  syncStates[jobId] = {
    sentIds: Array.from(sentSet).slice(-5000),
    nextBatchNumber: batchNum
  };

  await setStorageValue(CONFIG.STORAGE_KEYS.JOB_SYNC_STATE, syncStates);
  await setStorageValue(CONFIG.STORAGE_KEYS.PENDING_UPLOAD_QUEUE, queue);

  return await flushPendingQueueForJob(jobId);
}

/**
 * Flush persisted pending review batches safely with idempotency & retry support.
 */
export async function flushPendingQueueForJob(targetJobId = null) {
  if (flushInProgress) {
    return { cancelled: false, flushedCount: 0 };
  }
  flushInProgress = true;
  let flushedCount = 0;
  let cancelled = false;

  try {
    let queue = await getStorageValue(CONFIG.STORAGE_KEYS.PENDING_UPLOAD_QUEUE, []);
    if (!Array.isArray(queue) || queue.length === 0) {
      return { cancelled: false, flushedCount: 0 };
    }

    const remaining = [];
    for (let i = 0; i < queue.length; i++) {
      const batch = queue[i];
      if (targetJobId && batch.job_id !== targetJobId) {
        remaining.push(batch);
        continue;
      }

      const res = await serverFetch(
        '/api/reviews/submit-batch',
        {
          method: 'POST',
          body: JSON.stringify({
            job_id: batch.job_id,
            batch_number: batch.batch_number,
            idempotency_key: batch.idempotency_key,
            reviews: batch.reviews,
            collected_count: batch.collected_count
          })
        },
        {
          retries: 2,
          extraHeaders: { 'Idempotency-Key': batch.idempotency_key }
        }
      );

      if (res.data && res.data.status === 'cancelled') {
        cancelled = true;
        continue;
      }

      if (res.ok && res.data && res.data.success) {
        flushedCount += (batch.reviews || []).length;
      } else {
        remaining.push(batch);
      }
    }

    await setStorageValue(CONFIG.STORAGE_KEYS.PENDING_UPLOAD_QUEUE, remaining);
  } finally {
    flushInProgress = false;
  }

  return { cancelled, flushedCount };
}

export async function sendProgress(jobId, payload) {
  if (!jobId) return { cancelled: false };
  const res = await serverFetch('/api/reviews/progress', {
    method: 'POST',
    body: JSON.stringify({ job_id: jobId, ...payload })
  }, { retries: 1 });
  return {
    ok: res.ok,
    cancelled: Boolean(res.data && (res.data.cancelled || res.data.status === 'cancelled')),
    data: res.data
  };
}

export async function completeServerJob(jobId, collectedCount, partial = false, businessName = null) {
  if (!jobId) return null;
  await flushPendingQueueForJob(jobId);
  const res = await serverFetch('/api/reviews/complete', {
    method: 'POST',
    body: JSON.stringify({
      job_id: jobId,
      collected_count: collectedCount,
      partial,
      business_name: businessName
    })
  });
  await cleanupJobSyncState(jobId);
  return res.data;
}

export async function failServerJob(jobId, errorMessage, partial = false) {
  if (!jobId) return null;
  if (partial) {
    await flushPendingQueueForJob(jobId);
  }
  const res = await serverFetch('/api/reviews/fail', {
    method: 'POST',
    body: JSON.stringify({
      job_id: jobId,
      error_message: errorMessage,
      partial
    })
  });
  await cleanupJobSyncState(jobId);
  return res.data;
}

export async function cancelServerJob(jobId, reason = 'Cancelled by user') {
  if (!jobId) return null;
  const res = await serverFetch('/api/reviews/cancel', {
    method: 'POST',
    body: JSON.stringify({ job_id: jobId, reason })
  });
  await cleanupJobSyncState(jobId);
  return res.data;
}

export async function cleanupJobSyncState(jobId) {
  const syncStates = await getStorageValue(CONFIG.STORAGE_KEYS.JOB_SYNC_STATE, {});
  if (syncStates[jobId]) {
    delete syncStates[jobId];
    await setStorageValue(CONFIG.STORAGE_KEYS.JOB_SYNC_STATE, syncStates);
  }
}

export async function getQueueStats() {
  const queue = await getStorageValue(CONFIG.STORAGE_KEYS.PENDING_UPLOAD_QUEUE, []);
  return {
    pendingBatchCount: Array.isArray(queue) ? queue.length : 0
  };
}
