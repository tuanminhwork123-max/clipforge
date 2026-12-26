function createTrashIcon() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("width", "14");
  svg.setAttribute("height", "14");
  svg.setAttribute("aria-hidden", "true");

  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", "M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14");
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.appendChild(path);
  return svg;
}

export function formatSec(sec) {
  const total = Math.max(0, Math.round(Number(sec) || 0));
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

export function renderSourceList({
  container,
  sources,
  selectedSourceId,
  onSelect,
  onDelete,
}) {
  if (!container) return;
  container.replaceChildren();
  if (!sources || !sources.length) {
    const empty = document.createElement("li");
    empty.className = "empty-note";
    empty.textContent = "Chua co video nao trong project. Bam + Add Video.";
    container.appendChild(empty);
    return;
  }

  for (const src of sources) {
    const li = document.createElement("li");
    li.className = `source-item${src.id === selectedSourceId ? " is-selected" : ""}`;

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "source-select-btn";
    selectBtn.addEventListener("click", () => onSelect(src.id));

    const title = document.createElement("span");
    title.className = "source-title";
    title.textContent = src.title || src.videoId || "YouTube Video";

    const meta = document.createElement("span");
    meta.className = "clip-meta";
    const clipCount = Array.isArray(src.clips) ? src.clips.length : 0;
    meta.textContent = `${formatSec(src.durationSec)} · ${clipCount} clips`;

    selectBtn.append(title, meta);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.setAttribute("aria-label", `Xoa video ${src.title || src.videoId || ""}`);
    delBtn.appendChild(createTrashIcon());
    delBtn.addEventListener("click", () => onDelete(src.id));

    li.append(selectBtn, delBtn);
    container.appendChild(li);
  }
}

export function renderClipList({
  container,
  clips,
  selectedClipId,
  batchSelectedIds,
  onSelect,
  onToggleBatch,
  onDelete,
}) {
  container.replaceChildren();
  if (!clips.length) {
    const empty = document.createElement("li");
    empty.className = "empty-note";
    empty.textContent = "Chua co clip. Hay dan link YouTube hoac bam Add Clip.";
    container.appendChild(empty);
    return;
  }

  for (const clip of clips) {
    const li = document.createElement("li");
    li.className = `clip-item${clip.id === selectedClipId ? " is-selected" : ""}`;

    const top = document.createElement("div");
    top.className = "clip-item-top";

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "clip-select-btn";
    selectBtn.addEventListener("click", () => onSelect(clip.id));

    const name = document.createElement("span");
    name.className = "clip-name";
    name.textContent = clip.title || "Untitled Clip";

    const meta = document.createElement("span");
    meta.className = "clip-meta";
    const dur = Math.max(0, (clip.endSec || 0) - (clip.startSec || 0)).toFixed(1);
    meta.textContent = `${formatSec(clip.startSec)} - ${formatSec(clip.endSec)} (${dur}s)`;

    selectBtn.append(name, meta);

    const score = document.createElement("span");
    score.className = "clip-score";
    score.textContent = `${clip.viralScore ?? 0}`;

    top.append(selectBtn, score);

    const actions = document.createElement("div");
    actions.className = "clip-item-actions";

    const cbLabel = document.createElement("label");
    cbLabel.className = "checkbox-label";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = batchSelectedIds.has(clip.id);
    cb.addEventListener("change", () => onToggleBatch(clip.id, cb.checked));
    const cbText = document.createElement("span");
    cbText.textContent = "Batch export";
    cbLabel.append(cb, cbText);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.setAttribute("aria-label", `Xoa ${clip.title || "clip"}`);
    delBtn.appendChild(createTrashIcon());
    delBtn.addEventListener("click", () => onDelete(clip.id));

    actions.append(cbLabel, delBtn);
    li.append(top, actions);
    container.appendChild(li);
  }
}

export function renderHeatmap({ container, legendEl, heatmap, clip }) {
  container.replaceChildren();
  if (!heatmap || !heatmap.length) {
    legendEl.textContent = "No heatmap";
    return;
  }

  const maxBars = 100;
  const step = Math.max(1, Math.ceil(heatmap.length / maxBars));
  const sampled = heatmap.filter((_, idx) => idx % step === 0);
  legendEl.textContent = `${heatmap.length} points`;

  for (const pt of sampled) {
    const bar = document.createElement("div");
    const pct = Math.max(10, Math.round((Number(pt.value) || 0) * 100));
    const inClip =
      clip && pt.endSec >= clip.startSec && pt.startSec <= clip.endSec;
    bar.className = `heatmap-bar${inClip ? " is-in-clip" : ""}`;
    bar.style.height = `${pct}%`;
    bar.title = `${formatSec(pt.startSec)} (${Math.round((pt.value || 0) * 100)}%)`;
    container.appendChild(bar);
  }
}

export function renderHookSuggestions({ container, hookOptions, onPick }) {
  container.replaceChildren();
  if (!hookOptions || !hookOptions.length) {
    const note = document.createElement("span");
    note.className = "empty-note";
    note.textContent = "Chua co goi y AI cho clip nay. Ban co the tu nhap ben duoi.";
    container.appendChild(note);
    return;
  }

  for (const text of hookOptions) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "hook-chip";
    btn.textContent = text;
    btn.addEventListener("click", () => onPick(text));
    container.appendChild(btn);
  }
}

export function renderSubtitleTable({ tbody, cues, onUpdatePreview, onSeekCue }) {
  tbody.replaceChildren();
  if (!cues || !cues.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 3;
    td.className = "empty-note";
    td.textContent = "Chua co phu de. Bam Prepare Subtitles.";
    tr.appendChild(td);
    tbody.appendChild(tr);
    onUpdatePreview("PHU DE DONG SE HIEN THI O DAY");
    return;
  }

  onUpdatePreview(cues[0].text || "");

  for (const cue of cues) {
    const tr = document.createElement("tr");
    tr.dataset.cueId = cue.id;

    const triggerSeek = () => {
      if (typeof onSeekCue === "function") {
        onSeekCue(Number(startInput.value) || 0, textInput.value || "");
      }
    };

    const startTd = document.createElement("td");
    const startInput = document.createElement("input");
    startInput.type = "number";
    startInput.step = "0.1";
    startInput.min = "0";
    startInput.className = "sub-time-input";
    startInput.value = Number(cue.startSec || 0).toFixed(2);
    startInput.setAttribute("aria-label", `Start time for ${cue.id}`);
    startTd.appendChild(startInput);

    const endTd = document.createElement("td");
    const endInput = document.createElement("input");
    endInput.type = "number";
    endInput.step = "0.1";
    endInput.min = "0";
    endInput.className = "sub-time-input";
    endInput.value = Number(cue.endSec || 0).toFixed(2);
    endInput.setAttribute("aria-label", `End time for ${cue.id}`);
    endTd.appendChild(endInput);

    const textTd = document.createElement("td");
    const textInput = document.createElement("input");
    textInput.type = "text";
    textInput.className = "sub-text-input";
    textInput.value = cue.text || "";
    textInput.setAttribute("aria-label", `Subtitle text for ${cue.id}`);
    textInput.addEventListener("input", () => onUpdatePreview(textInput.value));
    tr.addEventListener("click", triggerSeek);
    textTd.appendChild(textInput);

    tr.append(startTd, endTd, textTd);
    tbody.appendChild(tr);
  }
}

export function collectSubtitlesFromTable(tbody, existingCues = []) {
  const cueById = new Map(existingCues.map((c) => [c.id, c]));
  const rows = Array.from(tbody.querySelectorAll("tr[data-cue-id]"));
  return rows.map((row, idx) => {
    const id = row.dataset.cueId || `cue-${idx + 1}`;
    const [startInput, endInput] = row.querySelectorAll(".sub-time-input");
    const textInput = row.querySelector(".sub-text-input");
    const prev = cueById.get(id);
    const startSec = Math.max(0, Number(startInput?.value) || 0);
    const endSec = Math.max(startSec + 0.1, Number(endInput?.value) || startSec + 0.5);
    const text = (textInput?.value || "").trim();
    return {
      id,
      startSec,
      endSec,
      text,
      words: prev && prev.text === text ? prev.words || [] : [],
    };
  });
}

export function renderOutputLinks(container, filenames) {
  container.replaceChildren();
  const cacheBust = Date.now();
  for (const name of filenames.filter(Boolean)) {
    const link = document.createElement("a");
    link.className = "output-link";
    link.href = `/api/outputs/${encodeURIComponent(name)}?v=${cacheBust}`;
    link.download = name;
    link.textContent = `Download ${name}`;
    container.appendChild(link);
  }
}
