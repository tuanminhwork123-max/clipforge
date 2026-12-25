// YouTube IFrame Player wrapper with Review Focus #2 (101 / 150 embed-disabled fallback)
let ytApiPromise = null;

function loadYouTubeIframeApi() {
  if (window.YT && typeof window.YT.Player === "function") {
    return Promise.resolve(window.YT);
  }
  if (ytApiPromise) {
    return ytApiPromise;
  }
  ytApiPromise = new Promise((resolve, reject) => {
    const prevReady = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      if (typeof prevReady === "function") {
        prevReady();
      }
      resolve(window.YT);
    };
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.async = true;
    tag.onerror = () => {
      ytApiPromise = null;
      reject(new Error("YouTube IFrame API failed to load"));
    };
    document.head.appendChild(tag);
  });
  return ytApiPromise;
}

export class ClipPlayerController {
  constructor({ mountId, fallbackBannerEl, openYoutubeLinkEl }) {
    this.mountId = mountId;
    this.fallbackBannerEl = fallbackBannerEl;
    this.openYoutubeLinkEl = openYoutubeLinkEl;
    this.player = null;
    this.currentVideoId = null;
    this.currentStartSec = 0;
    this.embedBlocked = false;
    this.loopTimer = null;
  }

  _updateFallbackLink(videoId, startSec = 0) {
    if (!this.openYoutubeLinkEl || !videoId) return;
    const sec = Math.max(0, Math.floor(Number(startSec) || 0));
    this.openYoutubeLinkEl.href = `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}&t=${sec}s`;
  }

  showEmbedFallback(videoId, startSec = 0) {
    this.embedBlocked = true;
    this._updateFallbackLink(videoId, startSec);
    this.fallbackBannerEl.classList.remove("hidden");
  }

  hideEmbedFallback() {
    this.embedBlocked = false;
    this.fallbackBannerEl.classList.add("hidden");
  }

  stopLoop() {
    if (this.loopTimer) {
      clearInterval(this.loopTimer);
      this.loopTimer = null;
    }
  }

  async loadVideo(videoId, startSec = 0) {
    if (!videoId) return;
    this.stopLoop();
    this.hideEmbedFallback();
    this.currentStartSec = Math.max(0, Number(startSec) || 0);
    this._updateFallbackLink(videoId, this.currentStartSec);
    this.currentVideoId = videoId;

    let YT;
    try {
      YT = await loadYouTubeIframeApi();
    } catch {
      this.showEmbedFallback(this.currentVideoId, this.currentStartSec);
      return;
    }

    if (this.player && typeof this.player.loadVideoById === "function") {
      this.player.loadVideoById({ videoId, startSeconds: this.currentStartSec });
      return;
    }

    this.player = new YT.Player(this.mountId, {
      videoId,
      playerVars: {
        playsinline: 1,
        rel: 0,
        modestbranding: 1,
        start: Math.floor(this.currentStartSec),
      },
      events: {
        onError: (event) => {
          // Codes 101 and 150 mean embedding is disabled by owner/copyright holder.
          if (event?.data === 101 || event?.data === 150) {
            this.showEmbedFallback(this.currentVideoId, this.currentStartSec);
          }
        },
      },
    });
  }

  seekTo(seconds) {
    const target = Math.max(0, Number(seconds) || 0);
    this.currentStartSec = target;
    this._updateFallbackLink(this.currentVideoId, target);
    if (this.player && !this.embedBlocked && typeof this.player.seekTo === "function") {
      this.player.seekTo(target, true);
    }
  }

  getCurrentTime() {
    if (this.player && !this.embedBlocked && typeof this.player.getCurrentTime === "function") {
      return Number(this.player.getCurrentTime()) || 0;
    }
    return 0;
  }

  loopRange(startSec, endSec) {
    this.stopLoop();
    const start = Math.max(0, Number(startSec) || 0);
    const end = Math.max(start + 1, Number(endSec) || start + 1);
    this._updateFallbackLink(this.currentVideoId, start);

    if (!this.player || this.embedBlocked || typeof this.player.seekTo !== "function") {
      return false;
    }

    this.player.seekTo(start, true);
    if (typeof this.player.playVideo === "function") {
      this.player.playVideo();
    }

    this.loopTimer = setInterval(() => {
      if (!this.player || typeof this.player.getCurrentTime !== "function") return;
      const now = this.player.getCurrentTime();
      if (now >= end || now < start - 0.5) {
        this.player.seekTo(start, true);
      }
    }, 250);
    return true;
  }
}
