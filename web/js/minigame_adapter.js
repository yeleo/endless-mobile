/**
 * Unified Minigame Host Adapter for WeChat (wx.*) and Douyin (tt.*),
 * with Web browser fallback for local development.
 */
(function (global) {
  'use strict';

  const host = typeof wx !== 'undefined' ? wx : (typeof tt !== 'undefined' ? tt : null);
  const platform = typeof wx !== 'undefined' ? 'wechat' : (typeof tt !== 'undefined' ? 'douyin' : 'web');

  const adapter = {
    platform,
    cloudEndpoint: '',
    rewardedAdUnitId: '',

    initFileSystem(onReady) {
      if (host && host.getFileSystemManager && host.env && host.env.USER_DATA_PATH) {
        const fs = host.getFileSystemManager();
        const savesDir = host.env.USER_DATA_PATH + '/saves';
        try {
          fs.mkdirSync(savesDir, true);
        } catch (e) {
          // Directory may already exist
        }
        if (onReady) onReady(savesDir);
        return;
      }
      if (onReady) onReady('/saves');
    },

    syncSavesToCloud(pilotName, saveContent) {
      if (!this.cloudEndpoint) return Promise.resolve(false);
      return fetch(this.cloudEndpoint + '/saves/' + encodeURIComponent(pilotName), {
        method: 'PUT',
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        body: saveContent,
      }).then((r) => r.ok).catch(() => false);
    },

    isAdAvailable() {
      return !!(host && typeof host.createRewardedVideoAd === 'function' && this.rewardedAdUnitId);
    },

    showRewardedAd(slotId, callback) {
      if (!this.isAdAvailable()) {
        if (callback) callback(false);
        return;
      }
      try {
        const ad = host.createRewardedVideoAd({ adUnitId: this.rewardedAdUnitId });
        const onClose = (res) => {
          ad.offClose(onClose);
          const rewarded = !res || res.isEnded;
          if (callback) callback(!!rewarded);
        };
        ad.onClose(onClose);
        ad.show().catch(() => {
          ad.load().then(() => ad.show()).catch(() => {
            ad.offClose(onClose);
            if (callback) callback(false);
          });
        });
      } catch (e) {
        if (callback) callback(false);
      }
    }
  };

  global.__esMinigameBridge = adapter;
})(typeof window !== 'undefined' ? window : globalThis);
