/**
 * Independent Backend Server Configuration & Chrome Storage Utility
 * Zero authentication tokens or external third-party credentials.
 */
export const CONFIG = {
  // Local development fallback; override via Extension Options UI (e.g. https://your-server-domain.com)
  DEFAULT_API_BASE_URL: "http://localhost:8000",
  DEFAULT_BATCH_SIZE: 20,
  STORAGE_KEYS: {
    API_BASE_URL: "server_api_base_url",
    BATCH_SIZE: "server_batch_size",
    INSTANCE_ID: "extension_instance_id",
    PENDING_UPLOAD_QUEUE: "pending_upload_queue",
    JOB_SYNC_STATE: "job_sync_state"
  }
};

export async function getSettings() {
  return new Promise((resolve) => {
    chrome.storage.local.get(
      [
        CONFIG.STORAGE_KEYS.API_BASE_URL,
        CONFIG.STORAGE_KEYS.BATCH_SIZE,
        CONFIG.STORAGE_KEYS.INSTANCE_ID
      ],
      async (result) => {
        let instanceId = result[CONFIG.STORAGE_KEYS.INSTANCE_ID];
        if (!instanceId) {
          instanceId = (crypto && crypto.randomUUID)
            ? `ext_${crypto.randomUUID()}`
            : `ext_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
          await setSettings({ [CONFIG.STORAGE_KEYS.INSTANCE_ID]: instanceId });
        }

        const rawUrl = (result[CONFIG.STORAGE_KEYS.API_BASE_URL] || CONFIG.DEFAULT_API_BASE_URL).trim();
        const apiBaseUrl = rawUrl.replace(/\/+$/, "");

        resolve({
          apiBaseUrl,
          batchSize: Math.max(1, Math.min(200, parseInt(result[CONFIG.STORAGE_KEYS.BATCH_SIZE], 10) || CONFIG.DEFAULT_BATCH_SIZE)),
          instanceId
        });
      }
    );
  });
}

export async function setSettings(values) {
  return new Promise((resolve) => {
    chrome.storage.local.set(values, () => resolve(true));
  });
}
