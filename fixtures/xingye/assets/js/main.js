(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("js");

  var audio = document.getElementById("bgm");
  var musicButtons = Array.prototype.slice.call(document.querySelectorAll("[data-music-toggle]"));
  var audioFailed = false;

  musicButtons.forEach(function (button) {
    var label = button.querySelector("[data-music-label]");
    if (label) {
      button.dataset.defaultLabel = label.textContent;
    }
  });

  function setMusicLabels(text) {
    musicButtons.forEach(function (button) {
      var label = button.querySelector("[data-music-label]");
      if (label && text) label.textContent = text;
    });
  }

  function syncMusic(playing) {
    document.body.classList.toggle("music-on", playing);
    musicButtons.forEach(function (button) {
      button.setAttribute("aria-pressed", playing ? "true" : "false");
      var label = button.querySelector("[data-music-label]");
      if (!label) return;
      if (audioFailed) {
        label.textContent = "音乐暂时没能加载，请稍后再试";
      } else if (playing) {
        label.textContent = button.classList.contains("music-toggle") ? "夜曲播放中" : "正在播放 · 点一下暂停";
      } else {
        label.textContent = button.dataset.defaultLabel || "点开夜曲";
      }
    });
  }

  async function toggleMusic() {
    if (!audio) return;
    if (audioFailed) {
      setMusicLabels("音乐暂时没能加载，请稍后再试");
      return;
    }
    if (audio.paused) {
      try {
        await audio.play();
        syncMusic(true);
      } catch (_error) {
        syncMusic(false);
        setMusicLabels("没能开始播放，请再点一次试试");
      }
    } else {
      audio.pause();
      syncMusic(false);
    }
  }

  musicButtons.forEach(function (button) {
    button.addEventListener("click", toggleMusic);
  });

  if (audio) {
    audio.addEventListener("play", function () {
      syncMusic(true);
    });
    audio.addEventListener("pause", function () {
      syncMusic(false);
    });
    audio.addEventListener("ended", function () {
      try {
        audio.currentTime = 0;
      } catch (_error) {
        // Some older browsers do not allow resetting time here.
      }
      syncMusic(false);
    });
    audio.addEventListener("error", function () {
      audioFailed = true;
      syncMusic(false);
      setMusicLabels("音乐暂时没能加载，请稍后再试");
    });
  }

  var wave = document.getElementById("wave");
  if (wave) {
    var bars = Array.prototype.slice.call(wave.querySelectorAll("i"));
    var heights = [13, 24, 19, 36, 28, 52, 36, 68, 46, 78, 60, 44, 72, 54, 38, 64, 48, 30, 54, 40, 24, 36, 20, 26, 15, 11];
    bars.forEach(function (bar, index) {
      bar.style.setProperty("--h", heights[index % heights.length] + "px");
      bar.style.setProperty("--d", "-" + ((index * 0.073) % 0.8).toFixed(3) + "s");
    });
  }

  var quotes = [
    "“今天也辛苦了，剩下的路我陪你走。”",
    "“不用急着变得很厉害，先好好喘口气。”",
    "“你刚才说的那句，我认真记住了。”",
    "“输了也没关系，我还在你这边。”",
    "“睡不着就找我，今晚我不赶时间。”"
  ];
  var quoteIndex = 0;
  var quoteButton = document.getElementById("quoteButton");
  var quoteText = document.getElementById("quoteText");
  if (quoteButton && quoteText) {
    quoteButton.addEventListener("click", function () {
      var card = quoteButton.closest(".quote-card");
      if (card) card.classList.add("is-changing");
      window.setTimeout(function () {
        quoteIndex = (quoteIndex + 1) % quotes.length;
        quoteText.textContent = quotes[quoteIndex];
        if (card) card.classList.remove("is-changing");
      }, 180);
    });
  }

  var header = document.querySelector(".site-header");
  if (header) {
    var ticking = false;
    var updateHeader = function () {
      header.classList.toggle("is-stuck", window.scrollY > 28);
      ticking = false;
    };
    window.addEventListener("scroll", function () {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(updateHeader);
    }, { passive: true });
    updateHeader();
  }

  var revealItems = Array.prototype.slice.call(document.querySelectorAll("[data-reveal]"));
  var groups = [".moments-grid", ".companion-grid", ".about-copy"];
  groups.forEach(function (selector) {
    var group = document.querySelector(selector);
    if (!group) return;
    Array.prototype.slice.call(group.querySelectorAll("[data-reveal]")).forEach(function (item, index) {
      item.style.setProperty("--delay", Math.min(index * 0.075, 0.3).toFixed(3) + "s");
    });
  });

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduceMotion || !("IntersectionObserver" in window)) {
    revealItems.forEach(function (item) {
      item.classList.add("is-visible");
    });
  } else {
    var revealObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          revealObserver.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    revealItems.forEach(function (item) {
      revealObserver.observe(item);
    });
  }
})();
