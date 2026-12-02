(() => {
  const API_BASE = window.location.origin;

  let selectedJobId = null;
  let activeEventSource = null;

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    return fetch(`${API_BASE}${path}`, { ...options, headers });
  }

  async function checkServerHealth() {
    const pill = document.getElementById("server-status-pill");
    try {
      const res = await fetch(`${API_BASE}/api/health`);
      if (res.ok) {
        pill.textContent = "Server Online";
        pill.className = "pill pill-ok";
        return;
      }
    } catch (e) {}
    pill.textContent = "Server Offline";
    pill.className = "pill pill-err";
  }

  async function checkExtensionInstances() {
    const pill = document.getElementById("extension-status-pill");
    try {
      const res = await apiFetch("/api/extension/instances");
      if (!res.ok) return;
      const data = await res.json();
      const online = (data.instances || []).filter((i) => i.status === "online");
      if (online.length > 0) {
        pill.textContent = `Extension Connected (${online.length})`;
        pill.className = "pill pill-ok";
      } else {
        pill.textContent = "Extension Offline";
        pill.className = "pill pill-warn";
      }
    } catch (e) {}
  }

  async function loadJobs() {
    const listEl = document.getElementById("jobs-list");
    try {
      const res = await apiFetch("/api/reviews/jobs");
      if (!res.ok) return;
      const data = await res.json();
      const jobs = data.jobs || [];

      if (jobs.length === 0) {
        listEl.innerHTML = '<p class="empty-msg">No collection jobs yet.</p>';
        return;
      }

      listEl.innerHTML = "";
      jobs.forEach((job) => {
        const item = document.createElement("div");
        item.className = `job-item ${job.job_id === selectedJobId ? "selected" : ""}`;
        const pillClass = statusPillClass(job.status);
        item.innerHTML = `
          <div class="job-item-top">
            <span class="job-domain">${escapeHtml(job.business_name || job.domain)}</span>
            <span class="pill ${pillClass}">${escapeHtml(job.status)}</span>
          </div>
          <div class="job-meta">
            ${job.collected_count} / ${job.requested_count} reviews • ${escapeHtml(job.job_id)}
          </div>
        `;
        item.addEventListener("click", () => selectJob(job.job_id));
        listEl.appendChild(item);
      });

      if (!selectedJobId && jobs.length > 0) {
        selectJob(jobs[0].job_id);
      }
    } catch (e) {}
  }

  function statusPillClass(status) {
    if (status === "completed") return "pill-ok";
    if (status === "running" || status === "waiting_for_extension" || status === "queued" || status === "partial") {
      return "pill-warn";
    }
    if (status === "failed" || status === "cancelled") return "pill-err";
    return "pill-muted";
  }

  async function selectJob(jobId) {
    selectedJobId = jobId;
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }

    await refreshSelectedJobDetails();

    const sseUrl = `${API_BASE}/api/reviews/stream/${encodeURIComponent(jobId)}`;
    activeEventSource = new EventSource(sseUrl);
    activeEventSource.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.job) {
          renderJobSummary(msg.job);
        }
        if (msg.new_reviews && msg.new_reviews.length > 0) {
          appendReviews(msg.new_reviews);
        }
        if (["job_completed", "job_failed", "job_cancelled"].includes(msg.event)) {
          loadJobs();
          refreshSelectedJobDetails();
        }
      } catch (e) {}
    };
  }

  async function refreshSelectedJobDetails() {
    if (!selectedJobId) return;
    const res = await apiFetch(`/api/reviews/results/${encodeURIComponent(selectedJobId)}`);
    if (!res.ok) return;
    const data = await res.json();
    if (data.success) {
      renderJobSummary(data.job);
      renderReviewsTable(data.reviews || []);
    }
  }

  function renderJobSummary(job) {
    document.getElementById("detail-title").textContent = job.business_name || job.domain;
    document.getElementById("detail-subtitle").textContent = `${job.job_id} • Target: ${job.domain}`;

    document.getElementById("detail-stats").classList.remove("hidden");
    document.getElementById("progress-wrap").classList.remove("hidden");

    document.getElementById("stat-status").textContent = job.status.replace(/_/g, " ");
    document.getElementById("stat-collected").textContent = job.collected_count;
    document.getElementById("stat-requested").textContent = job.requested_count;
    document.getElementById("stat-percent").textContent = `${job.progress_percent}%`;
    document.getElementById("progress-bar").style.width = `${job.progress_percent}%`;

    const cancelBtn = document.getElementById("btn-cancel-job");
    const isActive = ["queued", "waiting_for_extension", "running"].includes(job.status);
    cancelBtn.classList.toggle("hidden", !isActive);

    const hasReviews = job.collected_count > 0;
    document.getElementById("btn-export-csv").classList.toggle("hidden", !hasReviews);
    document.getElementById("btn-export-json").classList.toggle("hidden", !hasReviews);

    const errBox = document.getElementById("detail-error");
    if (job.error_message) {
      errBox.textContent = job.error_message;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
  }

  function renderReviewsTable(reviews) {
    const tbody = document.getElementById("reviews-tbody");
    if (!reviews.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty-cell">Waiting for extension to submit review batches...</td></tr>';
      return;
    }
    tbody.innerHTML = "";
    reviews.forEach((r) => tbody.appendChild(createReviewRow(r)));
  }

  function appendReviews(newReviews) {
    const tbody = document.getElementById("reviews-tbody");
    const emptyCell = tbody.querySelector(".empty-cell");
    if (emptyCell) tbody.innerHTML = "";
    newReviews.forEach((r) => tbody.appendChild(createReviewRow(r)));
  }

  function createReviewRow(r) {
    const tr = document.createElement("tr");
    const stars = "★".repeat(r.rating || 5) + "☆".repeat(5 - (r.rating || 5));
    tr.innerHTML = `
      <td><strong>${escapeHtml(r.author_name || "Anonymous")}</strong></td>
      <td style="color:#fbbf24; white-space:nowrap;">${stars}</td>
      <td>
        <div>${escapeHtml(r.text || "(No text)")}</div>
        ${r.reply_text ? `<div class="reply-note"><strong>Owner Reply:</strong> ${escapeHtml(r.reply_text)}</div>` : ""}
      </td>
      <td style="white-space:nowrap; color:#94a3b8;">${escapeHtml(r.publish_time || "-")}</td>
      <td>#${r.batch_number || 1}</td>
    `;
    return tr;
  }

  function escapeHtml(str) {
    return String(str || "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[m]));
  }

  document.addEventListener("DOMContentLoaded", () => {
    checkServerHealth();
    checkExtensionInstances();
    loadJobs();

    setInterval(() => {
      loadJobs();
      checkExtensionInstances();
    }, 4000);

    document.getElementById("create-job-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const errEl = document.getElementById("job-form-error");
      errEl.classList.add("hidden");
      const domain = document.getElementById("input-domain").value.trim();
      const requested_count = parseInt(document.getElementById("input-count").value, 10) || 100;

      const res = await apiFetch("/api/reviews/create-job", {
        method: "POST",
        body: JSON.stringify({ domain, requested_count }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        errEl.textContent = data.message || "Failed to create job.";
        errEl.classList.remove("hidden");
        return;
      }
      document.getElementById("input-domain").value = "";
      await loadJobs();
      selectJob(data.job_id);
    });

    document.getElementById("btn-refresh-jobs").addEventListener("click", loadJobs);

    document.getElementById("btn-cancel-job").addEventListener("click", async () => {
      if (!selectedJobId) return;
      await apiFetch("/api/reviews/cancel", {
        method: "POST",
        body: JSON.stringify({ job_id: selectedJobId }),
      });
      await refreshSelectedJobDetails();
      await loadJobs();
    });

    const downloadExport = (fmt) => {
      if (!selectedJobId) return;
      const url = `${API_BASE}/api/reviews/results/${encodeURIComponent(selectedJobId)}/export?format=${fmt}`;
      window.open(url, "_blank");
    };
    document.getElementById("btn-export-csv").addEventListener("click", () => downloadExport("csv"));
    document.getElementById("btn-export-json").addEventListener("click", () => downloadExport("json"));
  });
})();
