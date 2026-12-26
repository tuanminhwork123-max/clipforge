function createIdempotencyKey() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `cf-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function requestJson(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (options.idempotent && !headers.has("Idempotency-Key")) {
    headers.set("Idempotency-Key", createIdempotencyKey());
  }

  const response = await fetch(url, {
    ...options,
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  if (response.status === 204) {
    return null;
  }

  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const errMsg = data?.error?.message || `HTTP ${response.status}`;
    const errCode = data?.error?.code || "API_ERROR";
    const err = new Error(errMsg);
    err.code = errCode;
    err.status = response.status;
    throw err;
  }
  return data;
}

export const api = {
  getHealth: () => requestJson("/api/health"),
  listProjects: (page = 1, pageSize = 20) =>
    requestJson(`/api/projects?page=${page}&pageSize=${pageSize}`),
  getProject: (projectId) => requestJson(`/api/projects/${encodeURIComponent(projectId)}`),
  createProject: (payload) =>
    requestJson("/api/projects", { method: "POST", body: payload }),
  deleteProject: (projectId) =>
    requestJson(`/api/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" }),
  analyzeProject: (payload) =>
    requestJson("/api/projects/analyze", { method: "POST", body: payload }),
  analyzeProjectSource: (projectId, payload) =>
    requestJson(`/api/projects/${encodeURIComponent(projectId)}/sources/analyze`, {
      method: "POST",
      body: payload,
    }),
  deleteProjectSource: (projectId, sourceId) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/sources/${encodeURIComponent(sourceId)}`,
      { method: "DELETE" }
    ),
  createClip: (projectId, payload) =>
    requestJson(`/api/projects/${encodeURIComponent(projectId)}/clips`, {
      method: "POST",
      body: payload,
    }),
  updateClip: (projectId, clipId, payload) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}`,
      { method: "PATCH", body: payload }
    ),
  deleteClip: (projectId, clipId) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}`,
      { method: "DELETE" }
    ),
  transcribeClip: (projectId, clipId) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/transcribe`,
      { method: "POST", idempotent: true }
    ),
  exportClip: (projectId, clipId) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/export`,
      { method: "POST", idempotent: true }
    ),
  exportBatch: (projectId, clipIds) =>
    requestJson(`/api/projects/${encodeURIComponent(projectId)}/export-batch`, {
      method: "POST",
      body: { clipIds },
      idempotent: true,
    }),
  getJob: (jobId) => requestJson(`/api/jobs/${encodeURIComponent(jobId)}`),
  getSocialAccounts: () => requestJson("/api/social/accounts"),
  connectSocialAccount: (platform, label = "") =>
    requestJson(`/api/social/${encodeURIComponent(platform)}/connect`, {
      method: "POST",
      body: label && label.trim() ? { label: label.trim() } : undefined,
    }),
  disconnectSocialAccount: (platform) =>
    requestJson(`/api/social/${encodeURIComponent(platform)}/disconnect`, {
      method: "DELETE",
    }),
  disconnectSocialAccountById: (accountId) =>
    requestJson(`/api/social/accounts/${encodeURIComponent(accountId)}`, {
      method: "DELETE",
    }),
  publishClip: (projectId, clipId, payload) =>
    requestJson(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/publish`,
      {
        method: "POST",
        body: payload,
        idempotent: true,
      }
    ),
};

export async function pollJob(jobId, onProgress, intervalMs = 1000) {
  while (true) {
    const job = await api.getJob(jobId);
    if (typeof onProgress === "function") {
      onProgress(job);
    }
    if (job.status === "COMPLETED") {
      return job;
    }
    if (job.status === "FAILED") {
      const msg = job.error?.message || "Job failed";
      const err = new Error(msg);
      err.code = job.error?.code || "JOB_ERROR";
      throw err;
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}
