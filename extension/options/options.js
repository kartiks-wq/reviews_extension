import { CONFIG, getSettings, setSettings } from '../scripts/config.js';
import {
  checkServerHealth,
  registerExtension,
  getQueueStats,
  flushPendingQueueForJob
} from '../scripts/serverSync.js';

function showStatus(elId, message, ok) {
  const el = document.getElementById(elId);
  el.textContent = message;
  el.className = `status ${ok ? 'status-ok' : 'status-err'}`;
}

async function renderOptionsState() {
  const settings = await getSettings();
  document.getElementById('api-base-url').value = settings.apiBaseUrl;
  document.getElementById('batch-size').value = settings.batchSize;
  document.getElementById('instance-id-display').textContent = settings.instanceId || '';

  const stats = await getQueueStats();
  document.getElementById('pending-queue-count').textContent = stats.pendingBatchCount;
}

document.addEventListener('DOMContentLoaded', async () => {
  await renderOptionsState();

  document.getElementById('btn-save-config').addEventListener('click', async () => {
    const rawUrl = document.getElementById('api-base-url').value.trim().replace(/\/+$/, '');
    const batchSize = parseInt(document.getElementById('batch-size').value, 10) || 20;

    if (!rawUrl || !/^https?:\/\/.+/i.test(rawUrl)) {
      showStatus('config-status', 'Enter a valid http:// or https:// server URL.', false);
      return;
    }

    await setSettings({
      [CONFIG.STORAGE_KEYS.API_BASE_URL]: rawUrl,
      [CONFIG.STORAGE_KEYS.BATCH_SIZE]: Math.max(1, Math.min(200, batchSize))
    });

    const ok = await checkServerHealth();
    if (ok) {
      await registerExtension();
    }
    showStatus(
      'config-status',
      ok ? `Connected to ${rawUrl} and registered extension.` : `Saved settings, but ${rawUrl}/api/health is currently unreachable.`,
      ok
    );
  });

  document.getElementById('btn-open-dashboard').addEventListener('click', async () => {
    const settings = await getSettings();
    chrome.tabs.create({ url: `${settings.apiBaseUrl}/dashboard` });
  });

  document.getElementById('btn-flush-queue').addEventListener('click', async () => {
    const res = await flushPendingQueueForJob();
    showStatus('queue-status', `Flushed ${res.flushedCount || 0} queued review(s).`, true);
    await renderOptionsState();
  });
});
