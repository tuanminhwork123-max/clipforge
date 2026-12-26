import { api, pollJob } from "./api.js";

const PLATFORM_LABELS = {
  youtube: "YouTube Shorts",
  tiktok: "TikTok",
  facebook: "Facebook Reels",
  instagram: "Instagram Reels",
};

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, v);
  }
  return node;
}

export function createPlatformIcon(platform) {
  const svg = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "18",
    height: "18",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "aria-hidden": "true",
    class: `platform-icon platform-${platform}`,
  });

  if (platform === "youtube") {
    svg.appendChild(
      svgEl("rect", { x: "2", y: "5", width: "20", height: "14", rx: "4" })
    );
    svg.appendChild(
      svgEl("polygon", {
        points: "10,9 16,12 10,15",
        fill: "currentColor",
        stroke: "none",
      })
    );
    return svg;
  }

  if (platform === "tiktok") {
    svg.appendChild(
      svgEl("path", {
        d: "M9 12a4 4 0 1 0 4 4V4a5 5 0 0 0 5 5",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
    return svg;
  }

  if (platform === "facebook") {
    svg.appendChild(
      svgEl("path", {
        d: "M18 2h-3a5 5 0 0 0-5 5v3H7v4h3v8h4v-8h3l1-4h-4V7a1 1 0 0 1 1-1h3z",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
    return svg;
  }

  // instagram
  svg.appendChild(
    svgEl("rect", { x: "3", y: "3", width: "18", height: "18", rx: "5" })
  );
  svg.appendChild(svgEl("circle", { cx: "12", cy: "12", r: "4" }));
  svg.appendChild(
    svgEl("circle", { cx: "17.5", cy: "6.5", r: "1", fill: "currentColor", stroke: "none" })
  );
  return svg;
}

function isSafeHttpUrl(url) {
  if (typeof url !== "string") return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function isLocalOrigin(origin) {
  try {
    const parsed = new URL(origin);
    return (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost")
    );
  } catch {
    return false;
  }
}

function getFocusableElements(container) {
  if (!container) return [];
  return Array.from(
    container.querySelectorAll(
      'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((node) => {
    const style = window.getComputedStyle(node);
    return style.display !== "none" && style.visibility !== "hidden";
  });
}

function trapDialogFocus(event, dialogEl) {
  if (event.key !== "Tab" || !dialogEl) return;
  const focusables = getFocusableElements(dialogEl);
  if (!focusables.length) {
    event.preventDefault();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (event.shiftKey) {
    if (document.activeElement === first || !dialogEl.contains(document.activeElement)) {
      event.preventDefault();
      last.focus();
    }
  } else if (document.activeElement === last || !dialogEl.contains(document.activeElement)) {
    event.preventDefault();
    first.focus();
  }
}

function createCapabilityBadge(text, variant = "neutral") {
  const span = document.createElement("span");
  span.className = `cap-badge cap-badge-${variant}`;
  span.textContent = text;
  return span;
}

export function initSocialUI({ showToast }) {
  const state = {
    accounts: [],
    activeProject: null,
    activeClip: null,
    oauthPollTimer: null,
    oauthPopup: null,
    lastFocusedEl: null,
    publishSeq: 0,
  };

  const el = {
    socialAccountsBtn: document.getElementById("socialAccountsBtn"),
    socialConnectedBadge: document.getElementById("socialConnectedBadge"),
    socialAccountsPanel: document.getElementById("socialAccountsPanel"),
    closeSocialPanelBtn: document.getElementById("closeSocialPanelBtn"),
    socialAccountsList: document.getElementById("socialAccountsList"),
    publishModal: document.getElementById("publishModal"),
    closePublishModalBtn: document.getElementById("closePublishModalBtn"),
    cancelPublishBtn: document.getElementById("cancelPublishBtn"),
    publishClipContext: document.getElementById("publishClipContext"),
    publishForm: document.getElementById("publishForm"),
    publishPlatformsGroup: document.getElementById("publishPlatformsGroup"),
    publishTitleInput: document.getElementById("publishTitleInput"),
    publishCaptionInput: document.getElementById("publishCaptionInput"),
    publishHashtagsInput: document.getElementById("publishHashtagsInput"),
    publishPrivacySelect: document.getElementById("publishPrivacySelect"),
    publishSubmitBtn: document.getElementById("publishSubmitBtn"),
    publishProgressWrap: document.getElementById("publishProgressWrap"),
    publishProgressLabel: document.getElementById("publishProgressLabel"),
    publishProgressBar: document.getElementById("publishProgressBar"),
    publishResultsList: document.getElementById("publishResultsList"),
  };

  function setPublishProgress(active, pct = 0, text = "") {
    el.publishProgressWrap.classList.toggle("hidden", !active);
    el.publishProgressBar.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    if (text) {
      el.publishProgressLabel.textContent = text;
    }
  }

  function updateConnectedBadge() {
    const connected = state.accounts.filter((a) => a.connected);
    const platformsConnected = new Set(connected.map((a) => a.platform)).size;
    el.socialConnectedBadge.textContent =
      connected.length > platformsConnected
        ? `${connected.length}`
        : `${platformsConnected}/4`;
    el.socialConnectedBadge.classList.toggle("is-active", connected.length > 0);
  }

  function renderAccountsList() {
    el.socialAccountsList.replaceChildren();
    if (!state.accounts.length) {
      const li = document.createElement("li");
      li.className = "empty-note";
      li.textContent = "Loading social platforms...";
      el.socialAccountsList.appendChild(li);
      return;
    }

    const byPlatform = new Map();
    for (const acct of state.accounts) {
      if (!byPlatform.has(acct.platform)) byPlatform.set(acct.platform, []);
      byPlatform.get(acct.platform).push(acct);
    }

    for (const [platform, entries] of byPlatform.entries()) {
      const connectedEntries = entries.filter((a) => a.connected && a.accountId);
      const caps = entries[0]?.capabilities || {};

      const li = document.createElement("li");
      li.className = `social-account-card${connectedEntries.length ? " is-connected" : ""}`;

      const top = document.createElement("div");
      top.className = "social-account-head";

      const identity = document.createElement("div");
      identity.className = "social-identity";
      identity.appendChild(createPlatformIcon(platform));

      const nameWrap = document.createElement("div");
      nameWrap.className = "social-name-wrap";
      const platLabel = document.createElement("span");
      platLabel.className = "social-platform-name";
      platLabel.textContent = PLATFORM_LABELS[platform] || platform;
      const status = document.createElement("span");
      status.className = `status-badge ${connectedEntries.length ? "is-connected" : "is-disconnected"}`;
      status.textContent = connectedEntries.length
        ? `${connectedEntries.length} account connected`
        : "Not Connected";
      nameWrap.append(platLabel, status);
      identity.appendChild(nameWrap);

      const addControls = document.createElement("div");
      addControls.className = "social-add-controls";

      const labelInput = document.createElement("input");
      labelInput.type = "text";
      labelInput.className = "input-control social-label-input";
      labelInput.placeholder = "Nhan (tuy chon)";
      labelInput.setAttribute("aria-label", `Nhan cho tai khoan ${PLATFORM_LABELS[platform] || platform}`);

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn btn-primary btn-sm";
      addBtn.textContent = "+ Add Account";
      addBtn.addEventListener("click", () => {
        handleConnect(platform, addBtn, labelInput.value);
      });

      addControls.append(labelInput, addBtn);
      top.append(identity, addControls);
      li.appendChild(top);

      if (connectedEntries.length) {
        const subList = document.createElement("ul");
        subList.className = "social-subaccounts-list";
        for (const acct of connectedEntries) {
          const row = document.createElement("li");
          row.className = "social-subaccount-row";

          const info = document.createElement("div");
          info.className = "social-subaccount-info";
          const acctName = document.createElement("span");
          acctName.className = "social-subaccount-name";
          acctName.textContent = acct.accountName || acct.accountId;
          info.appendChild(acctName);
          if (acct.label) {
            info.appendChild(createCapabilityBadge(acct.label, "info"));
          }

          const discBtn = document.createElement("button");
          discBtn.type = "button";
          discBtn.className = "btn btn-danger btn-sm";
          discBtn.textContent = "Disconnect";
          discBtn.addEventListener("click", () => {
            handleDisconnectAccount(acct.accountId, platform, acct.accountName || acct.accountId, discBtn);
          });

          row.append(info, discBtn);
          subList.appendChild(row);
        }
        li.appendChild(subList);
      }

      const capsRow = document.createElement("div");
      capsRow.className = "social-caps-row";
      capsRow.appendChild(
        createCapabilityBadge(
          caps.supportsDirectPublic ? "Direct Public" : "Private / Sandbox Only",
          caps.supportsDirectPublic ? "info" : "warn"
        )
      );
      if (caps.supportsDraft) {
        capsRow.appendChild(createCapabilityBadge("Draft Ready", "neutral"));
      }
      li.appendChild(capsRow);

      if (caps.notes) {
        const note = document.createElement("p");
        note.className = "social-account-note";
        note.textContent = caps.notes;
        li.appendChild(note);
      }

      el.socialAccountsList.appendChild(li);
    }
  }

  function renderPublishPlatformOptions() {
    el.publishPlatformsGroup.replaceChildren();
    const connectedAccounts = state.accounts.filter((a) => a.connected && a.accountId);

    for (const acct of state.accounts) {
      if (!acct.connected || !acct.accountId) continue;
      const row = document.createElement("label");
      row.className = "publish-platform-option";

      const left = document.createElement("div");
      left.className = "publish-platform-left";

      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.name = "accountIds";
      checkbox.value = acct.accountId;
      checkbox.checked = true;

      left.append(checkbox, createPlatformIcon(acct.platform));

      const textWrap = document.createElement("div");
      textWrap.className = "publish-platform-text";
      const nameSpan = document.createElement("span");
      nameSpan.className = "social-platform-name";
      const baseTitle = PLATFORM_LABELS[acct.platform] || acct.platform;
      nameSpan.textContent = acct.label
        ? `${baseTitle} — ${acct.label}`
        : baseTitle;

      const subSpan = document.createElement("span");
      subSpan.className = "clip-meta";
      if (acct.capabilities && !acct.capabilities.supportsDirectPublic) {
        subSpan.textContent = `${acct.accountName || "Connected"} - ${acct.capabilities.notes || "Private/Draft only"}`;
      } else {
        subSpan.textContent = acct.accountName || "Connected";
      }
      textWrap.append(nameSpan, subSpan);

      left.appendChild(textWrap);
      row.appendChild(left);
      el.publishPlatformsGroup.appendChild(row);
    }

    if (connectedAccounts.length === 0) {
      const promptBox = document.createElement("div");
      promptBox.className = "publish-empty-connect";
      const msg = document.createElement("span");
      msg.className = "clip-meta";
      msg.textContent = "Chua co tai khoan nao duoc ket noi. Hay ket noi it nhat 1 kenh.";
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-secondary btn-sm";
      openBtn.textContent = "Open Social Accounts";
      openBtn.addEventListener("click", () => {
        closePublishModal();
        openAccountsDrawer();
      });
      promptBox.append(msg, openBtn);
      el.publishPlatformsGroup.appendChild(promptBox);
    }
  }

  function renderPublishResults(resultsMap) {
    el.publishResultsList.replaceChildren();
    if (!resultsMap || typeof resultsMap !== "object") return;

    for (const [key, outcome] of Object.entries(resultsMap)) {
      const platform = outcome?.platform || key;
      const succeeded = outcome?.status === "SUCCEEDED";
      const li = document.createElement("li");
      li.className = `publish-result-row ${succeeded ? "is-succeeded" : "is-failed"}`;

      const head = document.createElement("div");
      head.className = "publish-result-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "social-identity";
      titleWrap.appendChild(createPlatformIcon(platform));
      const label = document.createElement("span");
      label.className = "social-platform-name";
      const baseTitle = PLATFORM_LABELS[platform] || platform;
      const subName = outcome?.label || outcome?.accountName;
      label.textContent = subName ? `${baseTitle} (${subName})` : baseTitle;
      titleWrap.appendChild(label);

      const badge = document.createElement("span");
      badge.className = `status-badge ${succeeded ? "is-connected" : "is-failed"}`;
      badge.textContent = outcome?.status || "UNKNOWN";

      head.append(titleWrap, badge);
      li.appendChild(head);

      if (succeeded) {
        if (isSafeHttpUrl(outcome.postUrl)) {
          const link = document.createElement("a");
          link.className = "output-link";
          link.href = outcome.postUrl;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = outcome.postUrl;
          li.appendChild(link);
        } else if (outcome.postId) {
          const idNote = document.createElement("span");
          idNote.className = "clip-meta";
          idNote.textContent = `Post ID: ${outcome.postId}`;
          li.appendChild(idNote);
        }
      } else {
        const errText = document.createElement("p");
        errText.className = "publish-error-text";
        errText.textContent = outcome?.error || "Publish failed";
        li.appendChild(errText);
      }

      el.publishResultsList.appendChild(li);
    }
  }

  async function refreshAccounts() {
    try {
      const res = await api.getSocialAccounts();
      state.accounts = Array.isArray(res?.accounts) ? res.accounts : [];
      updateConnectedBadge();
      renderAccountsList();
      if (!el.publishModal.classList.contains("hidden")) {
        renderPublishPlatformOptions();
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function stopOAuthWatcher() {
    if (state.oauthPollTimer) {
      clearInterval(state.oauthPollTimer);
      state.oauthPollTimer = null;
    }
    state.oauthPopup = null;
  }

  async function handleConnect(platform, btn, label = "") {
    btn.disabled = true;
    try {
      const { authUrl } = await api.connectSocialAccount(platform, label);
      if (!isSafeHttpUrl(authUrl)) {
        throw new Error("Invalid OAuth URL returned by server.");
      }
      stopOAuthWatcher();
      const popup = window.open(
        authUrl,
        "clipforge_oauth",
        "width=560,height=700,menubar=no,toolbar=no"
      );
      if (!popup) {
        showToast("Popup bi chan. Hay cho phep popup cho ClipForge roi thu lai.", true);
        return;
      }
      state.oauthPopup = popup;
      state.oauthPollTimer = setInterval(() => {
        if (!state.oauthPopup || state.oauthPopup.closed) {
          stopOAuthWatcher();
          refreshAccounts();
        }
      }, 500);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function handleDisconnectAccount(accountId, platform, displayName, btn) {
    btn.disabled = true;
    try {
      await api.disconnectSocialAccountById(accountId);
      await refreshAccounts();
      showToast(`Da ngat ket noi ${PLATFORM_LABELS[platform] || platform} (${displayName}).`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  function restoreFocus(fallbackEl = null) {
    const target = state.lastFocusedEl;
    state.lastFocusedEl = null;
    if (target && typeof target.focus === "function" && target.isConnected) {
      target.focus();
      return;
    }
    if (fallbackEl && typeof fallbackEl.focus === "function") {
      fallbackEl.focus();
    }
  }

  function openAccountsDrawer() {
    state.lastFocusedEl =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    el.socialAccountsPanel.classList.remove("hidden");
    refreshAccounts();
    el.closeSocialPanelBtn.focus();
  }

  function closeAccountsDrawer() {
    el.socialAccountsPanel.classList.add("hidden");
    restoreFocus(el.socialAccountsBtn);
  }

  function closePublishModal() {
    el.publishModal.classList.add("hidden");
    restoreFocus();
  }

  async function openPublishModal(project, clip) {
    if (!project || !clip) return;
    if (!clip.outputFilename) {
      showToast("Hay Export MP4 truoc khi dang len Social.", true);
      return;
    }
    state.activeProject = project;
    state.activeClip = clip;
    state.lastFocusedEl =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    el.publishClipContext.textContent = `${clip.title || "Untitled Clip"} (${clip.outputFilename})`;
    el.publishTitleInput.value = clip.title || "";
    el.publishCaptionInput.value = clip.hookText || "";
    el.publishHashtagsInput.value = "#shorts #gaming";
    el.publishPrivacySelect.value = "PRIVATE";
    el.publishResultsList.replaceChildren();
    setPublishProgress(false, 0, "");

    el.publishModal.classList.remove("hidden");
    renderPublishPlatformOptions();
    el.publishTitleInput.focus();

    await refreshAccounts();
    if (el.publishModal.classList.contains("hidden")) {
      return;
    }
    renderPublishPlatformOptions();
  }

  // Event listeners
  el.socialAccountsBtn.addEventListener("click", openAccountsDrawer);
  el.closeSocialPanelBtn.addEventListener("click", closeAccountsDrawer);
  el.socialAccountsPanel.addEventListener("click", (e) => {
    if (e.target === el.socialAccountsPanel) {
      closeAccountsDrawer();
    }
  });

  el.closePublishModalBtn.addEventListener("click", closePublishModal);
  el.cancelPublishBtn.addEventListener("click", closePublishModal);
  el.publishModal.addEventListener("click", (e) => {
    if (e.target === el.publishModal) {
      closePublishModal();
    }
  });

  document.addEventListener("keydown", (e) => {
    const publishOpen = !el.publishModal.classList.contains("hidden");
    const accountsOpen = !el.socialAccountsPanel.classList.contains("hidden");
    if (!publishOpen && !accountsOpen) return;

    if (e.key === "Escape") {
      if (publishOpen) {
        closePublishModal();
      } else if (accountsOpen) {
        closeAccountsDrawer();
      }
      return;
    }

    if (e.key === "Tab") {
      trapDialogFocus(e, publishOpen ? el.publishModal : el.socialAccountsPanel);
    }
  });

  window.addEventListener("message", (event) => {
    if (
      event.origin !== window.location.origin &&
      !isLocalOrigin(event.origin)
    ) {
      return;
    }
    if (!state.oauthPopup || event.source !== state.oauthPopup) {
      return;
    }
    if (event.data?.type === "clipforge:oauth-complete") {
      stopOAuthWatcher();
      refreshAccounts();
      const name = PLATFORM_LABELS[event.data.platform] || event.data.platform || "Social";
      showToast(`Da ket noi ${name} thanh cong!`);
    } else if (event.data?.type === "clipforge:oauth-error") {
      stopOAuthWatcher();
      const name = PLATFORM_LABELS[event.data.platform] || event.data.platform || "Social";
      const errText = event.data.error || "Ket noi that bai";
      showToast(`${name}: ${errText}`, true);
    }
  });

  el.publishForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeProject || !state.activeClip) return;

    const checkedAccountIds = Array.from(
      el.publishPlatformsGroup.querySelectorAll('input[name="accountIds"]:checked')
    ).map((cb) => cb.value);

    if (!checkedAccountIds.length) {
      showToast("Chon it nhat 1 tai khoan da ket noi de dang.", true);
      return;
    }

    const title = el.publishTitleInput.value.trim();
    if (!title) {
      showToast("Title khong duoc de trong.", true);
      return;
    }

    const caption = el.publishCaptionInput.value.trim();
    const hashtags = el.publishHashtagsInput.value.trim();
    const description = [caption, hashtags].filter(Boolean).join("\n\n");
    const privacy = el.publishPrivacySelect.value || "PRIVATE";

    const runSeq = ++state.publishSeq;
    const isModalActive = () =>
      !el.publishModal.classList.contains("hidden") && state.publishSeq === runSeq;

    el.publishSubmitBtn.disabled = true;
    el.publishResultsList.replaceChildren();
    setPublishProgress(true, 15, "Dang tao tac vu Publish...");

    try {
      const { jobId } = await api.publishClip(
        state.activeProject.id,
        state.activeClip.id,
        {
          accountIds: checkedAccountIds,
          title,
          description,
          privacy,
        }
      );

      const doneJob = await pollJob(jobId, (job) => {
        if (!isModalActive()) return;
        setPublishProgress(
          true,
          job.progress || 25,
          `Publishing: ${job.progress || 25}%`
        );
      });

      const results = doneJob?.result?.accounts || doneJob?.result?.platforms || {};
      if (isModalActive()) {
        renderPublishResults(results);
        setPublishProgress(true, 100, "Publish job completed.");
      }

      const outcomes = Object.values(results);
      const okCount = outcomes.filter((o) => o?.status === "SUCCEEDED").length;
      const failCount = outcomes.filter((o) => o?.status === "FAILED").length;

      if (failCount === 0 && okCount > 0) {
        showToast(`Dang thanh cong len ${okCount} nen tang!`);
      } else if (okCount > 0 && failCount > 0) {
        showToast(`Thanh cong ${okCount}, that bai ${failCount}. Xem chi tiet ben duoi.`, true);
      } else {
        showToast("Dang bai that bai. Kiem tra chi tiet loi ben duoi.", true);
      }
    } catch (err) {
      showToast(err.message, true);
      if (isModalActive()) {
        setPublishProgress(false, 0, "");
      }
    } finally {
      el.publishSubmitBtn.disabled = false;
    }
  });

  refreshAccounts();

  return {
    refreshAccounts,
    openAccountsDrawer,
    openPublishModal,
  };
}
