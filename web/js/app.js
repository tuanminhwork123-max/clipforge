import { api, pollJob } from "./api.js";
import {
  collectSubtitlesFromTable,
  renderClipList,
  renderHeatmap,
  renderHookSuggestions,
  renderOutputLinks,
  renderSourceList,
  renderSubtitleTable,
} from "./editor.js";
import { ClipPlayerController } from "./player.js";
import { initSocialUI } from "./social.js";

const GEMINI_STORAGE_KEY = "clipforge.geminiApiKey";

const state = {
  project: null,
  selectedSourceId: null,
  selectedClipId: null,
  frameRatio: "16:9",
  batchIds: new Set(),
  toastTimer: null,
  subSyncTimer: null,
};

const el = {
  pillFfmpeg: document.getElementById("pillFfmpeg"),
  pillNvenc: document.getElementById("pillNvenc"),
  pillCuda: document.getElementById("pillCuda"),
  pillGemini: document.getElementById("pillGemini"),
  projectSelect: document.getElementById("projectSelect"),
  newProjectBtn: document.getElementById("newProjectBtn"),
  deleteProjectBtn: document.getElementById("deleteProjectBtn"),
  heroNewProjectBtn: document.getElementById("heroNewProjectBtn"),
  heroAddVideoBtn: document.getElementById("heroAddVideoBtn"),
  workspaceSubtitle: document.getElementById("workspaceSubtitle"),
  openAddVideoBtn: document.getElementById("openAddVideoBtn"),
  sourceList: document.getElementById("sourceList"),
  newProjectModal: document.getElementById("newProjectModal"),
  closeNewProjectModalBtn: document.getElementById("closeNewProjectModalBtn"),
  cancelNewProjectBtn: document.getElementById("cancelNewProjectBtn"),
  newProjectForm: document.getElementById("newProjectForm"),
  newProjectNameInput: document.getElementById("newProjectNameInput"),
  createProjectSubmitBtn: document.getElementById("createProjectSubmitBtn"),
  addVideoModal: document.getElementById("addVideoModal"),
  closeAddVideoModalBtn: document.getElementById("closeAddVideoModalBtn"),
  cancelAddVideoBtn: document.getElementById("cancelAddVideoBtn"),
  addVideoContext: document.getElementById("addVideoContext"),
  analyzeForm: document.getElementById("analyzeForm"),
  youtubeUrlInput: document.getElementById("youtubeUrlInput"),
  geminiKeyInput: document.getElementById("geminiKeyInput"),
  analyzeSubmitBtn: document.getElementById("analyzeSubmitBtn"),
  addManualClipBtn: document.getElementById("addManualClipBtn"),
  clipList: document.getElementById("clipList"),
  batchExportBtn: document.getElementById("batchExportBtn"),
  batchProgressWrap: document.getElementById("batchProgressWrap"),
  batchProgressLabel: document.getElementById("batchProgressLabel"),
  batchProgressBar: document.getElementById("batchProgressBar"),
  batchOutputLinks: document.getElementById("batchOutputLinks"),
  activeClipDuration: document.getElementById("activeClipDuration"),
  shortsPreview: document.getElementById("shortsPreview"),
  previewBgImg: document.getElementById("previewBgImg"),
  frameRatioGroup: document.getElementById("frameRatioGroup"),
  hookTextLabel: document.getElementById("hookTextLabel"),
  liveHookOverlay: document.getElementById("liveHookOverlay"),
  liveSubPreview: document.getElementById("liveSubPreview"),
  heatmapStrip: document.getElementById("heatmapStrip"),
  heatmapLegend: document.getElementById("heatmapLegend"),
  startSecInput: document.getElementById("startSecInput"),
  endSecInput: document.getElementById("endSecInput"),
  setStartPlayheadBtn: document.getElementById("setStartPlayheadBtn"),
  setEndPlayheadBtn: document.getElementById("setEndPlayheadBtn"),
  loopClipBtn: document.getElementById("loopClipBtn"),
  saveClipBtn: document.getElementById("saveClipBtn"),
  clipTitleInput: document.getElementById("clipTitleInput"),
  hookSuggestions: document.getElementById("hookSuggestions"),
  hookTextInput: document.getElementById("hookTextInput"),
  prepareSubtitlesBtn: document.getElementById("prepareSubtitlesBtn"),
  transcribeProgressWrap: document.getElementById("transcribeProgressWrap"),
  transcribeProgressLabel: document.getElementById("transcribeProgressLabel"),
  transcribeProgressBar: document.getElementById("transcribeProgressBar"),
  subtitleTableBody: document.getElementById("subtitleTableBody"),
  exportClipBtn: document.getElementById("exportClipBtn"),
  exportProgressWrap: document.getElementById("exportProgressWrap"),
  exportProgressLabel: document.getElementById("exportProgressLabel"),
  exportProgressBar: document.getElementById("exportProgressBar"),
  singleOutputLinks: document.getElementById("singleOutputLinks"),
  publishClipBtn: document.getElementById("publishClipBtn"),
  publishClipHint: document.getElementById("publishClipHint"),
  toastRegion: document.getElementById("toastRegion"),
};

const player = new ClipPlayerController({
  mountId: "ytPlayerMount",
  fallbackBannerEl: document.getElementById("embedFallbackBanner"),
  openYoutubeLinkEl: document.getElementById("embedOpenYoutubeLink"),
});

function showToast(message, isError = false) {
  el.toastRegion.textContent = message;
  el.toastRegion.classList.toggle("is-error", isError);
  el.toastRegion.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    el.toastRegion.classList.add("hidden");
  }, 4500);
}

function getProjectSources() {
  if (!state.project) return [];
  if (Array.isArray(state.project.sources)) return state.project.sources;
  return [];
}

function getSelectedSource() {
  const sources = getProjectSources();
  if (!sources.length) return null;
  if (state.selectedSourceId) {
    const found = sources.find((s) => s.id === state.selectedSourceId);
    if (found) return found;
  }
  return sources[0];
}

function getSelectedClip() {
  const src = getSelectedSource();
  const clips = src ? src.clips || [] : state.project?.clips || [];
  if (!state.selectedClipId) return null;
  return clips.find((c) => c.id === state.selectedClipId) || null;
}

function syncClipIntoProjectState(updatedClip) {
  if (!state.project || !updatedClip) return;
  for (const src of getProjectSources()) {
    const idx = (src.clips || []).findIndex((c) => c.id === updatedClip.id);
    if (idx !== -1) {
      src.clips[idx] = updatedClip;
    }
  }
  const flatIdx = (state.project.clips || []).findIndex((c) => c.id === updatedClip.id);
  if (flatIdx !== -1) {
    state.project.clips[flatIdx] = updatedClip;
  }
}

function updateDurationBadge() {
  const start = Number(el.startSecInput.value) || 0;
  const end = Number(el.endSecInput.value) || 0;
  el.activeClipDuration.textContent = `${Math.max(0, end - start).toFixed(1)}s`;
}

function syncLiveSubtitleFromPlayhead() {
  const clip = getSelectedClip();
  if (!clip) return;
  const cues = collectSubtitlesFromTable(el.subtitleTableBody, clip.subtitles || []);
  if (!cues.length) {
    el.liveSubPreview.textContent = "PHU DE DONG SE HIEN THI O DAY";
    return;
  }
  const now = player.getCurrentTime();
  if (!(now > 0)) return;
  const startSec = Number(el.startSecInput.value) || 0;
  const endSec = Math.max(startSec + 0.5, Number(el.endSecInput.value) || startSec + 0.5);
  const relSec = now - startSec;
  if (relSec < -0.2 || relSec > (endSec - startSec) + 0.2) {
    return;
  }
  const active = cues.find((c) => relSec >= c.startSec && relSec <= c.endSec);
  el.liveSubPreview.textContent = active ? active.text : "";
}

function syncHookPreview() {
  const text = el.hookTextInput.value.trim();
  el.liveHookOverlay.textContent = text || "Chon hoac nhap Hook text de xem truoc";
}

function syncFrameRatioUI(ratio = "16:9") {
  const normalized = ["16:9", "1:1", "9:16"].includes(ratio) ? ratio : "16:9";
  state.frameRatio = normalized;
  if (el.shortsPreview) {
    el.shortsPreview.dataset.frame = normalized;
  }
  if (el.frameRatioGroup) {
    el.frameRatioGroup.querySelectorAll("[data-frame-ratio]").forEach((btn) => {
      const active = btn.dataset.frameRatio === normalized;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    });
  }
  if (el.hookTextLabel) {
    el.hookTextLabel.textContent =
      normalized === "9:16"
        ? "Hook Text (tren cung khung 9:16)"
        : `Hook Text (ngoai khung ${normalized})`;
  }
}

function updatePreviewBackground(videoId) {
  if (!el.previewBgImg) return;
  if (!videoId) {
    el.previewBgImg.classList.add("hidden");
    el.previewBgImg.removeAttribute("src");
    return;
  }

  const encodedId = encodeURIComponent(videoId);
  const hqUrl = `https://i.ytimg.com/vi/${encodedId}/hqdefault.jpg`;
  el.previewBgImg.dataset.fallbackApplied = "0";
  el.previewBgImg.onerror = () => {
    if (el.previewBgImg.dataset.fallbackApplied !== "1") {
      el.previewBgImg.dataset.fallbackApplied = "1";
      el.previewBgImg.src = hqUrl;
    } else {
      el.previewBgImg.classList.add("hidden");
    }
  };
  el.previewBgImg.onload = () => {
    if (
      el.previewBgImg.naturalWidth <= 120 &&
      el.previewBgImg.dataset.fallbackApplied !== "1"
    ) {
      el.previewBgImg.dataset.fallbackApplied = "1";
      el.previewBgImg.src = hqUrl;
      return;
    }
    el.previewBgImg.classList.remove("hidden");
  };
  el.previewBgImg.src = `https://i.ytimg.com/vi/${encodedId}/maxresdefault.jpg`;
}

function renderActiveClip() {
  const source = getSelectedSource();
  const clip = getSelectedClip();
  const hasProject = Boolean(state.project);
  const hasSource = Boolean(source);
  const hasClip = Boolean(clip);
  const isExported = Boolean(clip?.outputFilename);

  if (el.deleteProjectBtn) el.deleteProjectBtn.disabled = !hasProject;
  el.addManualClipBtn.disabled = !hasProject || !hasSource;
  el.saveClipBtn.disabled = !hasClip;
  el.prepareSubtitlesBtn.disabled = !hasClip;
  el.exportClipBtn.disabled = !hasClip;
  el.publishClipBtn.disabled = !isExported;
  el.batchExportBtn.disabled = !hasProject || state.batchIds.size === 0;

  if (el.workspaceSubtitle) {
    el.workspaceSubtitle.textContent = hasProject
      ? `Project: ${state.project.name || state.project.title} (${getProjectSources().length} videos)`
      : "Tao Project theo streamer/chu de, them nhieu link YouTube va cat clip doc 1080x1920.";
  }

  if (!hasClip) {
    el.publishClipHint.textContent = "Chon clip va Export MP4 de dang len Social.";
  } else if (!isExported) {
    el.publishClipHint.textContent = "Export MP4 truoc de bat tinh nang dang Social.";
  } else {
    el.publishClipHint.textContent = `San sang dang: ${clip.outputFilename}`;
  }

  renderSourceList({
    container: el.sourceList,
    sources: getProjectSources(),
    selectedSourceId: source?.id || null,
    onSelect: (sourceId) => selectSource(sourceId),
    onDelete: (sourceId) => handleDeleteSource(sourceId),
  });

  renderClipList({
    container: el.clipList,
    clips: source?.clips || [],
    selectedClipId: state.selectedClipId,
    batchSelectedIds: state.batchIds,
    onSelect: (clipId) => selectClip(clipId),
    onToggleBatch: (clipId, checked) => {
      if (checked) state.batchIds.add(clipId);
      else state.batchIds.delete(clipId);
      el.batchExportBtn.disabled = !state.project || state.batchIds.size === 0;
    },
    onDelete: (clipId) => handleDeleteClip(clipId),
  });

  renderHeatmap({
    container: el.heatmapStrip,
    legendEl: el.heatmapLegend,
    heatmap: source?.heatmap || [],
    clip,
  });

  if (!clip) {
    el.clipTitleInput.value = "";
    el.hookTextInput.value = "";
    el.startSecInput.value = "0";
    el.endSecInput.value = "60";
    renderHookSuggestions({ container: el.hookSuggestions, hookOptions: [], onPick: () => {} });
    renderSubtitleTable({
      tbody: el.subtitleTableBody,
      cues: [],
      onUpdatePreview: (t) => { el.liveSubPreview.textContent = t; },
    });
    renderOutputLinks(el.singleOutputLinks, []);
    syncFrameRatioUI(state.frameRatio);
    syncHookPreview();
    updateDurationBadge();
    return;
  }

  el.clipTitleInput.value = clip.title || "";
  el.hookTextInput.value = clip.hookText || "";
  el.startSecInput.value = String(clip.startSec ?? 0);
  el.endSecInput.value = String(clip.endSec ?? 60);
  syncFrameRatioUI(clip.frameRatio || "16:9");
  syncHookPreview();
  updateDurationBadge();

  renderHookSuggestions({
    container: el.hookSuggestions,
    hookOptions: clip.hookOptions || [],
    onPick: (picked) => {
      el.hookTextInput.value = picked;
      syncHookPreview();
    },
  });

  renderSubtitleTable({
    tbody: el.subtitleTableBody,
    cues: clip.subtitles || [],
    onUpdatePreview: (t) => {
      el.liveSubPreview.textContent = t || "PHU DE DONG SE HIEN THI O DAY";
    },
    onSeekCue: (relStart, text) => {
      const clipStart = Number(el.startSecInput.value) || 0;
      player.seekTo(clipStart + relStart);
      if (text) {
        el.liveSubPreview.textContent = text;
      }
    },
  });

  renderOutputLinks(el.singleOutputLinks, clip.outputFilename ? [clip.outputFilename] : []);
}

async function selectClip(clipId, seekPlayer = true) {
  state.selectedClipId = clipId;
  renderActiveClip();
  const clip = getSelectedClip();
  if (clip && seekPlayer) {
    player.seekTo(clip.startSec);
  }
}

async function selectSource(sourceId) {
  const src = getProjectSources().find((s) => s.id === sourceId) || null;
  state.selectedSourceId = src ? src.id : null;
  state.selectedClipId = src?.clips?.[0]?.id || null;
  updatePreviewBackground(src?.videoId || null);
  renderActiveClip();
  if (src?.videoId) {
    const firstStart = src.clips?.[0]?.startSec || 0;
    await player.loadVideo(src.videoId, firstStart);
  } else {
    player.stopLoop();
  }
}

async function loadProject(project, preferredSourceId = null) {
  state.project = project;
  state.batchIds = new Set();
  const sources = getProjectSources();
  const targetSource =
    (preferredSourceId && sources.find((s) => s.id === preferredSourceId)) ||
    sources[0] ||
    null;
  state.selectedSourceId = targetSource ? targetSource.id : null;
  state.selectedClipId = targetSource?.clips?.[0]?.id || null;
  updatePreviewBackground(targetSource?.videoId || null);
  renderActiveClip();
  if (targetSource?.videoId) {
    const firstStart = targetSource.clips?.[0]?.startSec || 0;
    await player.loadVideo(targetSource.videoId, firstStart);
  } else {
    player.stopLoop();
  }
}

async function refreshProjectsDropdown(activeId = null) {
  try {
    const res = await api.listProjects(1, 30);
    const current = activeId || state.project?.id || "";
    el.projectSelect.replaceChildren();
    const defaultOpt = document.createElement("option");
    defaultOpt.value = "";
    defaultOpt.textContent = "-- Project da luu --";
    el.projectSelect.appendChild(defaultOpt);

    for (const item of res.data || []) {
      const opt = document.createElement("option");
      opt.value = item.id;
      const srcLabel = typeof item.sourceCount === "number" ? `${item.sourceCount} videos, ` : "";
      opt.textContent = `${item.name || item.title} (${srcLabel}${item.clipCount} clips)`;
      if (item.id === current) opt.selected = true;
      el.projectSelect.appendChild(opt);
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

async function refreshHealth() {
  try {
    const health = await api.getHealth();
    el.pillFfmpeg.classList.toggle("is-ready", Boolean(health.ffmpegReady));
    el.pillNvenc.classList.toggle("is-ready", Boolean(health.nvencAvailable));
    el.pillCuda.classList.toggle("is-ready", Boolean(health.cudaAvailable));
    el.pillGemini.classList.toggle("is-ready", Boolean(health.geminiConfigured));
  } catch {
    // Non-blocking health check
  }
}

async function saveActiveClipChanges(silent = false) {
  const clip = getSelectedClip();
  if (!state.project || !clip) return null;

  const startSec = Math.max(0, Number(el.startSecInput.value) || 0);
  const endSec = Math.max(0.5, Number(el.endSecInput.value) || 0);
  if (endSec <= startSec) {
    showToast("End phai lon hon Start.", true);
    return null;
  }

  const subtitles = collectSubtitlesFromTable(el.subtitleTableBody, clip.subtitles || []);
  const updated = await api.updateClip(state.project.id, clip.id, {
    title: el.clipTitleInput.value.trim() || clip.title,
    startSec,
    endSec,
    hookText: el.hookTextInput.value.trim(),
    frameRatio: clip.frameRatio || state.frameRatio || "16:9",
    subtitles,
  });

  syncClipIntoProjectState(updated);
  renderActiveClip();
  if (!silent) showToast("Da luu thay doi clip.");
  return updated;
}

async function handleDeleteSource(sourceId) {
  if (!state.project) return;
  const src = getProjectSources().find((s) => s.id === sourceId);
  const label = src?.title || src?.videoId || sourceId;
  if (!window.confirm(`Xoa video "${label}" khoi project nay? (File MP4 da export trong outputs/ van duoc giu lai)`)) {
    return;
  }
  try {
    await api.deleteProjectSource(state.project.id, sourceId);
    const refreshed = await api.getProject(state.project.id);
    const nextSourceId =
      state.selectedSourceId === sourceId ? null : state.selectedSourceId;
    await loadProject(refreshed, nextSourceId);
    await refreshProjectsDropdown(refreshed.id);
    showToast("Da xoa video khoi project.");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function handleDeleteClip(clipId) {
  if (!state.project) return;
  try {
    await api.deleteClip(state.project.id, clipId);
    for (const src of getProjectSources()) {
      src.clips = (src.clips || []).filter((c) => c.id !== clipId);
    }
    state.project.clips = (state.project.clips || []).filter((c) => c.id !== clipId);
    state.batchIds.delete(clipId);
    if (state.selectedClipId === clipId) {
      const activeSrc = getSelectedSource();
      state.selectedClipId = activeSrc?.clips?.[0]?.id || null;
    }
    renderActiveClip();
    showToast("Da xoa clip.");
  } catch (err) {
    showToast(err.message, true);
  }
}

function setProgress(wrapEl, barEl, labelEl, active, pct = 0, text = "") {
  wrapEl.classList.toggle("hidden", !active);
  barEl.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  if (text) labelEl.textContent = text;
}

function openNewProjectModal() {
  el.newProjectNameInput.value = "";
  el.newProjectModal.classList.remove("hidden");
  el.newProjectNameInput.focus();
}

function closeNewProjectModal() {
  el.newProjectModal.classList.add("hidden");
}

function openAddVideoModal() {
  if (el.addVideoContext) {
    el.addVideoContext.textContent = state.project
      ? `Them video vao project "${state.project.name || state.project.title}".`
      : "Tao project moi va phan tich highlight tu link YouTube.";
  }
  el.addVideoModal.classList.remove("hidden");
  el.youtubeUrlInput.focus();
}

function closeAddVideoModal() {
  el.addVideoModal.classList.add("hidden");
}

// Event Wiring
el.newProjectBtn?.addEventListener("click", openNewProjectModal);
el.heroNewProjectBtn?.addEventListener("click", openNewProjectModal);
el.closeNewProjectModalBtn?.addEventListener("click", closeNewProjectModal);
el.cancelNewProjectBtn?.addEventListener("click", closeNewProjectModal);
el.newProjectModal?.addEventListener("click", (e) => {
  if (e.target === el.newProjectModal) closeNewProjectModal();
});

el.openAddVideoBtn?.addEventListener("click", openAddVideoModal);
el.heroAddVideoBtn?.addEventListener("click", openAddVideoModal);
el.closeAddVideoModalBtn?.addEventListener("click", closeAddVideoModal);
el.cancelAddVideoBtn?.addEventListener("click", closeAddVideoModal);
el.addVideoModal?.addEventListener("click", (e) => {
  if (e.target === el.addVideoModal) closeAddVideoModal();
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (el.newProjectModal && !el.newProjectModal.classList.contains("hidden")) {
    closeNewProjectModal();
  } else if (el.addVideoModal && !el.addVideoModal.classList.contains("hidden")) {
    closeAddVideoModal();
  }
});

el.newProjectForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = el.newProjectNameInput.value.trim();
  if (!name) return;
  el.createProjectSubmitBtn.disabled = true;
  try {
    const project = await api.createProject({ name });
    closeNewProjectModal();
    await loadProject(project);
    await refreshProjectsDropdown(project.id);
    showToast(`Da tao project "${project.name}". Hay bam + Add Video!`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.createProjectSubmitBtn.disabled = false;
  }
});

el.analyzeForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const youtubeUrl = el.youtubeUrlInput.value.trim();
  const geminiApiKey = el.geminiKeyInput.value.trim();
  if (!youtubeUrl) return;

  if (geminiApiKey) {
    localStorage.setItem(GEMINI_STORAGE_KEY, geminiApiKey);
  }

  el.analyzeSubmitBtn.disabled = true;
  const analyzeLabelEl = el.analyzeSubmitBtn.querySelector("span") || el.analyzeSubmitBtn;
  analyzeLabelEl.textContent = "Analyzing...";
  try {
    let project;
    let addedSourceId = null;
    if (state.project) {
      const prevIds = new Set(getProjectSources().map((s) => s.id));
      project = await api.analyzeProjectSource(state.project.id, {
        youtubeUrl,
        geminiApiKey: geminiApiKey || undefined,
      });
      const added = (project.sources || []).find((s) => !prevIds.has(s.id));
      addedSourceId = added ? added.id : project.sources?.[project.sources.length - 1]?.id || null;
    } else {
      project = await api.analyzeProject({
        youtubeUrl,
        geminiApiKey: geminiApiKey || undefined,
      });
      addedSourceId = project.sources?.[0]?.id || null;
    }
    closeAddVideoModal();
    el.youtubeUrlInput.value = "";
    await loadProject(project, addedSourceId);
    await refreshProjectsDropdown(project.id);
    const activeSrc = getSelectedSource();
    showToast(`Da them video voi ${(activeSrc?.clips || []).length} clip de xuat.`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.analyzeSubmitBtn.disabled = false;
    analyzeLabelEl.textContent = "Analyze Stream";
  }
});

el.projectSelect.addEventListener("change", async () => {
  const id = el.projectSelect.value;
  if (!id) return;
  try {
    const project = await api.getProject(id);
    await loadProject(project);
  } catch (err) {
    showToast(err.message, true);
  }
});

el.deleteProjectBtn?.addEventListener("click", async () => {
  if (!state.project) return;
  const projectName = state.project.name || state.project.title || state.project.id;
  if (!window.confirm(`Xoa project "${projectName}"? (File MP4 da export trong outputs/ van duoc giu lai)`)) {
    return;
  }
  const deletingId = state.project.id;
  el.deleteProjectBtn.disabled = true;
  try {
    await api.deleteProject(deletingId);
    state.project = null;
    state.selectedSourceId = null;
    state.selectedClipId = null;
    state.batchIds = new Set();
    player.stopLoop();
    updatePreviewBackground(null);
    await refreshProjectsDropdown();
    const firstOpt = Array.from(el.projectSelect.options).find((o) => o.value);
    if (firstOpt) {
      el.projectSelect.value = firstOpt.value;
      const nextProject = await api.getProject(firstOpt.value);
      await loadProject(nextProject);
    } else {
      el.projectSelect.value = "";
      renderActiveClip();
    }
    showToast("Da xoa project.");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    if (el.deleteProjectBtn) el.deleteProjectBtn.disabled = !state.project;
  }
});

el.addManualClipBtn.addEventListener("click", async () => {
  if (!state.project) return;
  const playhead = Math.max(0, Math.floor(player.getCurrentTime()));
  const duration = Number(state.project.durationSec) || playhead + 60;
  const endSec = Math.min(duration > 0 ? duration : playhead + 60, playhead + 60);
  const startSec = endSec > playhead ? playhead : Math.max(0, endSec - 30);

  try {
    const src = getSelectedSource();
    const clip = await api.createClip(state.project.id, {
      sourceId: src?.id || undefined,
      title: `Manual Clip ${(src?.clips || state.project.clips || []).length + 1}`,
      startSec,
      endSec: Math.max(startSec + 1, endSec),
      hookText: "",
      frameRatio: state.frameRatio || "16:9",
    });
    if (src) {
      src.clips = src.clips || [];
      src.clips.push(clip);
    }
    state.project.clips.push(clip);
    await selectClip(clip.id);
    showToast("Da them clip thu cong.");
  } catch (err) {
    showToast(err.message, true);
  }
});

el.hookTextInput.addEventListener("input", syncHookPreview);
if (el.frameRatioGroup) {
  el.frameRatioGroup.querySelectorAll("[data-frame-ratio]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextRatio = btn.dataset.frameRatio || "16:9";
      const activeClip = getSelectedClip();
      if (activeClip) {
        activeClip.frameRatio = nextRatio;
      }
      syncFrameRatioUI(nextRatio);
      if (activeClip && state.project) {
        saveActiveClipChanges(true).catch((err) => showToast(err.message, true));
      }
    });
  });
}
el.startSecInput.addEventListener("input", updateDurationBadge);
el.endSecInput.addEventListener("input", updateDurationBadge);

document.querySelectorAll("[data-nudge-target]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.nudgeTarget;
    const delta = Number(btn.dataset.delta) || 0;
    const input = target === "start" ? el.startSecInput : el.endSecInput;
    const next = Math.max(0, (Number(input.value) || 0) + delta);
    input.value = next.toFixed(1);
    updateDurationBadge();
    player.seekTo(next);
  });
});

el.setStartPlayheadBtn.addEventListener("click", () => {
  el.startSecInput.value = player.getCurrentTime().toFixed(1);
  updateDurationBadge();
});

el.setEndPlayheadBtn.addEventListener("click", () => {
  el.endSecInput.value = player.getCurrentTime().toFixed(1);
  updateDurationBadge();
});

el.loopClipBtn.addEventListener("click", () => {
  const started = player.loopRange(el.startSecInput.value, el.endSecInput.value);
  if (!started) {
    showToast("Khong the phat embed; hay dung nut Open on YouTube va chinh tay.", true);
  }
});

el.saveClipBtn.addEventListener("click", async () => {
  try {
    await saveActiveClipChanges(false);
  } catch (err) {
    showToast(err.message, true);
  }
});

el.prepareSubtitlesBtn.addEventListener("click", async () => {
  const clip = getSelectedClip();
  if (!state.project || !clip) return;
  const targetProjectId = state.project.id;

  el.prepareSubtitlesBtn.disabled = true;
  setProgress(el.transcribeProgressWrap, el.transcribeProgressBar, el.transcribeProgressLabel, true, 15, "Dang tai doan & chay faster-whisper...");
  try {
    const saved = await saveActiveClipChanges(true);
    if (!saved) return;
    const { jobId } = await api.transcribeClip(targetProjectId, clip.id);
    await pollJob(jobId, (job) => {
      setProgress(el.transcribeProgressWrap, el.transcribeProgressBar, el.transcribeProgressLabel, true, job.progress || 25, `Whisper: ${job.progress || 25}%`);
    });
    if (state.project?.id !== targetProjectId) return;
    const refreshed = await api.getProject(targetProjectId);
    if (state.project?.id !== targetProjectId) return;
    const prevSourceId = state.selectedSourceId;
    const prevClipId = state.selectedClipId;
    state.project = refreshed;
    state.selectedSourceId = prevSourceId;
    state.selectedClipId = prevClipId;
    renderActiveClip();
    showToast("Da tao phu de xong. Ban co the sua truc tiep truoc khi Export.");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.prepareSubtitlesBtn.disabled = false;
    setTimeout(() => setProgress(el.transcribeProgressWrap, el.transcribeProgressBar, el.transcribeProgressLabel, false), 1000);
  }
});

el.exportClipBtn.addEventListener("click", async () => {
  const clip = getSelectedClip();
  if (!state.project || !clip) return;
  const targetProjectId = state.project.id;

  el.exportClipBtn.disabled = true;
  setProgress(el.exportProgressWrap, el.exportProgressBar, el.exportProgressLabel, true, 15, "Dang render Short 1080x1920...");
  try {
    const saved = await saveActiveClipChanges(true);
    if (!saved) return;
    const { jobId } = await api.exportClip(targetProjectId, clip.id);
    const doneJob = await pollJob(jobId, (job) => {
      setProgress(el.exportProgressWrap, el.exportProgressBar, el.exportProgressLabel, true, job.progress || 30, `Rendering: ${job.progress || 30}%`);
    });
    if (state.project?.id !== targetProjectId) return;
    const refreshed = await api.getProject(targetProjectId);
    if (state.project?.id !== targetProjectId) return;
    const prevSourceId = state.selectedSourceId;
    const prevClipId = state.selectedClipId;
    state.project = refreshed;
    state.selectedSourceId = prevSourceId;
    state.selectedClipId = prevClipId;
    renderActiveClip();
    if (doneJob.result?.outputFilename) {
      renderOutputLinks(el.singleOutputLinks, [doneJob.result.outputFilename]);
    }
    showToast("Xuat clip MP4 1080x1920 thanh cong!");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.exportClipBtn.disabled = false;
    setTimeout(() => setProgress(el.exportProgressWrap, el.exportProgressBar, el.exportProgressLabel, false), 1200);
  }
});

el.batchExportBtn.addEventListener("click", async () => {
  if (!state.project || state.batchIds.size === 0) return;
  const targetProjectId = state.project.id;

  el.batchExportBtn.disabled = true;
  setProgress(el.batchProgressWrap, el.batchProgressBar, el.batchProgressLabel, true, 10, "Dang batch export...");
  try {
    const { jobId } = await api.exportBatch(targetProjectId, Array.from(state.batchIds));
    const doneJob = await pollJob(jobId, (job) => {
      setProgress(el.batchProgressWrap, el.batchProgressBar, el.batchProgressLabel, true, job.progress || 20, `Batch: ${job.progress || 20}%`);
    });
    if (state.project?.id !== targetProjectId) return;
    const files = (doneJob.result?.outputs || []).map((o) => o.outputFilename);
    renderOutputLinks(el.batchOutputLinks, files);
    const refreshed = await api.getProject(targetProjectId);
    if (state.project?.id !== targetProjectId) return;
    const prevSourceId = state.selectedSourceId;
    const prevClipId = state.selectedClipId;
    state.project = refreshed;
    state.selectedSourceId = prevSourceId;
    state.selectedClipId = prevClipId;
    renderActiveClip();
    showToast(`Da xuat xong ${files.length} clip.`);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    el.batchExportBtn.disabled = state.batchIds.size === 0;
    setTimeout(() => setProgress(el.batchProgressWrap, el.batchProgressBar, el.batchProgressLabel, false), 1200);
  }
});

// Init
const socialUI = initSocialUI({ showToast });

el.publishClipBtn.addEventListener("click", () => {
  const clip = getSelectedClip();
  if (!state.project || !clip) return;
  socialUI.openPublishModal(state.project, clip);
});

const savedKey = localStorage.getItem(GEMINI_STORAGE_KEY);
if (savedKey) {
  el.geminiKeyInput.value = savedKey;
}
refreshHealth();
refreshProjectsDropdown();
renderActiveClip();
if (!state.subSyncTimer) {
  state.subSyncTimer = setInterval(syncLiveSubtitleFromPlayhead, 150);
}
