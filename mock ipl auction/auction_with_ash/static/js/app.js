(() => {
  "use strict";

  const SET_LABELS = {
    "2Cr": "₹2.00 Cr Set",
    "1.5Cr": "₹1.50 Cr Set",
    Bat: "Batters",
    WK: "Wicketkeepers",
    All: "All-Rounders",
    Fast: "Fast Bowlers",
    Spin: "Spin Bowlers",
  };
  const SET_ORDER = ["2Cr", "1.5Cr", "Bat", "WK", "All", "Fast", "Spin"];

  const state = {
    user: null,
    publicSettings: null,
    teams: [],
    selectedCreateTeamId: null,
    createMode: "mega",
    joinPreview: null,
    selectedJoinTeamId: null,
    roomCode: null,
    roomState: null,
    activeTab: "stage",
    selectedSquadTeamId: null,
    ws: null,
    wsRetryTimer: null,
    localClockTimer: null,
    lastServerTs: 0,
    lastTimeLeft: 0,
    soundEnabled: true,
    voiceLang: "both", // 'both' | 'en' | 'hi' | 'off'
    voiceUnlocked: false,
    cachedVoices: [],
    selectedJudgeTeamId: null,
    lastSpokenHammer: "",
    lastEventKey: "",
    audioCtx: null,
    bidInFlight: false,
    lowPurseAlertedKey: "",
    lowPurseLastRepeatTs: 0,
    lowPurseBannerDismissedKey: "",
    lowPurseTimers: [],
    tradeClockTimer: null,
    resumableRoom: null,
    resumeModalMode: "return",
    lastSoldTickerSig: "",
    liveStatsTimer: null,
  };

  const LOW_PURSE_THRESHOLD_CR = 15.0;
  const LOW_PURSE_REPEAT_MS = 150000; // Re-notify every 2.5 minutes while purse stays low

  // ---- Utilities ----
  const $ = (id) => document.getElementById(id);

  function esc(val) {
    const s = String(val ?? "");
    return s
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtCr(val) {
    const num = Number(val || 0);
    return `₹${num.toFixed(2)} Cr`;
  }

  function haptic(pattern = 14) {
    try {
      if (navigator.vibrate) navigator.vibrate(pattern);
    } catch {
      // ignore unsupported devices
    }
  }

  function refreshVoices() {
    if (!("speechSynthesis" in window)) return [];
    const v = window.speechSynthesis.getVoices() || [];
    if (v.length) state.cachedVoices = v;
    return state.cachedVoices;
  }

  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    refreshVoices();
    try {
      window.speechSynthesis.addEventListener("voiceschanged", refreshVoices);
    } catch {
      window.speechSynthesis.onvoiceschanged = refreshVoices;
    }
  }

  function unlockAudioAndVoice() {
    try {
      if (!state.audioCtx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (AC) state.audioCtx = new AC();
      }
      if (state.audioCtx && state.audioCtx.state === "suspended") {
        state.audioCtx.resume().catch(() => {});
      }
    } catch {
      // ignore
    }
    if (!state.voiceUnlocked && "speechSynthesis" in window) {
      try {
        refreshVoices();
        window.speechSynthesis.resume();
        const primer = new SpeechSynthesisUtterance(" ");
        primer.volume = 0.01;
        primer.rate = 2;
        window.speechSynthesis.speak(primer);
        state.voiceUnlocked = true;
      } catch {
        // ignore
      }
    }
  }

  function formatCrSpeech(val, lang = state.voiceLang, ascii = false) {
    const num = Number(val || 0);
    const crore = Math.floor(num + 1e-9);
    const lakh = Math.round((num - crore) * 100);
    if (lang === "hi" && !ascii) {
      if (crore > 0 && lakh > 0) return `${crore} करोड़ ${lakh} लाख रुपये`;
      if (crore > 0) return `${crore} करोड़ रुपये`;
      return `${lakh} लाख रुपये`;
    }
    if (crore > 0 && lakh > 0) return `${crore} crore ${lakh} lakh`;
    if (crore > 0) return `${crore} crore`;
    return `${lakh} lakh`;
  }

  function findHindiVoice() {
    const voices = refreshVoices();
    if (!voices.length) return null;
    const hiHints = ["swara", "kalpana", "google हिन्दी", "hindi", "lekha", "neerja"];
    for (const hint of hiHints) {
      const match = voices.find((v) => v.name.toLowerCase().includes(hint) && (v.lang || "").toLowerCase().startsWith("hi"));
      if (match) return match;
    }
    return voices.find((v) => (v.lang || "").toLowerCase().startsWith("hi")) || null;
  }

  function pickFemaleVoice(lang) {
    const voices = refreshVoices();
    if (!voices.length) return null;
    if (lang === "hi") {
      const hi = findHindiVoice();
      if (hi) return hi;
    }
    const preferredNames = [
      "neerja", "heera", "veena", "google uk english female", "samantha",
      "victoria", "karen", "moira", "zira", "tessa", "aria", "jenny",
      "susan", "fiona", "hazel", "female", "serena", "kate",
    ];
    for (const hint of preferredNames) {
      const match = voices.find((v) => v.name.toLowerCase().includes(hint));
      if (match) return match;
    }
    const enIn = voices.find((v) => (v.lang || "").toLowerCase().startsWith("en-in"));
    if (enIn) return enIn;
    const enAny = voices.find((v) => (v.lang || "").toLowerCase().startsWith("en"));
    return enAny || voices[0];
  }

  let speakTimer = null;
  const speechQueue = [];
  let speechActive = false;

  const STAR_INTROS = {
    "virat kohli": {
      titleEn: "none other than the King of Cricket",
      shortEn: "the King",
      titleHi: "क्रिकेट के बादशाह, किंग कोहली",
      shortHi: "किंग कोहली",
      titleAs: "cricket ke baadshah, the King of Cricket",
      shortAs: "King Kohli",
    },
    "rohit sharma": {
      titleEn: "the Hitman",
      shortEn: "the Hitman",
      titleHi: "द हिटमैन",
      shortHi: "हिटमैन",
      titleAs: "the Hitman",
      shortAs: "the Hitman",
    },
    "ms dhoni": {
      titleEn: "Captain Cool",
      shortEn: "Mahi",
      titleHi: "कैप्टन कूल",
      shortHi: "माही",
      titleAs: "Captain Cool",
      shortAs: "Mahi",
    },
    "jasprit bumrah": {
      titleEn: "the yorker king of world cricket",
      shortEn: "Bumrah",
      titleHi: "दुनिया के सबसे खतरनाक यॉर्कर किंग",
      shortHi: "बुमराह",
      titleAs: "duniya ke sabse khatarnak yorker king",
      shortAs: "Bumrah",
    },
    "hardik pandya": {
      titleEn: "the fearless match-winning all-rounder",
      shortEn: "Hardik",
      titleHi: "बेखौफ ऑलराउंडर",
      shortHi: "हार्दिक",
      titleAs: "fearless match-winning all-rounder",
      shortAs: "Hardik",
    },
    "suryakumar yadav": {
      titleEn: "Mister 360 himself",
      shortEn: "Sky",
      titleHi: "मिस्टर 360",
      shortHi: "सूर्या",
      titleAs: "Mister 360",
      shortAs: "Surya",
    },
    "ravindra jadeja": {
      titleEn: "Sir Jadeja, the three-dimensional superstar",
      shortEn: "Jadeja",
      titleHi: "सर जडेजा",
      shortHi: "जडेजा",
      titleAs: "Sir Jadeja",
      shortAs: "Jadeja",
    },
    "rishabh pant": {
      titleEn: "the explosive keeper-batter",
      shortEn: "Pant",
      titleHi: "विस्फोटक विकेटकीपर बल्लेबाज़",
      shortHi: "पंत",
      titleAs: "explosive keeper-batter",
      shortAs: "Pant",
    },
    "kl rahul": {
      titleEn: "the classy stroke-maker",
      shortEn: "Rahul",
      titleHi: "क्लासी बल्लेबाज़",
      shortHi: "राहुल",
      titleAs: "classy stroke-maker",
      shortAs: "Rahul",
    },
    "shubman gill": {
      titleEn: "the Prince of Indian cricket",
      shortEn: "the Prince",
      titleHi: "भारतीय क्रिकेट के प्रिंस",
      shortHi: "प्रिंस",
      titleAs: "Indian cricket ke Prince",
      shortAs: "the Prince",
    },
    "rashid khan": {
      titleEn: "the wizard of leg-spin",
      shortEn: "Rashid",
      titleHi: "लेग स्पिन के जादूगर",
      shortHi: "राशिद",
      titleAs: "leg-spin ke jaadugar",
      shortAs: "Rashid",
    },
    "pat cummins": {
      titleEn: "the World Cup winning captain",
      shortEn: "Cummins",
      titleHi: "वर्ल्ड कप विजेता कप्तान",
      shortHi: "कमिंस",
      titleAs: "World Cup winning captain",
      shortAs: "Cummins",
    },
    "mitchell starc": {
      titleEn: "the thunderbolt left-arm pacer",
      shortEn: "Starc",
      titleHi: "तूफानी तेज़ गेंदबाज़",
      shortHi: "स्टार्क",
      titleAs: "toofani fast bowler",
      shortAs: "Starc",
    },
    "jos buttler": {
      titleEn: "the dangerous power-hitter",
      shortEn: "Buttler",
      titleHi: "धमाकेदार ओपनर",
      shortHi: "बटलर",
      titleAs: "dangerous power-hitter",
      shortAs: "Buttler",
    },
    "heinrich klaasen": {
      titleEn: "the six-hitting machine",
      shortEn: "Klaasen",
      titleHi: "छक्कों की मशीन",
      shortHi: "क्लासेन",
      titleAs: "six-hitting machine",
      shortAs: "Klaasen",
    },
    "travis head": {
      titleEn: "the fearless powerplay destroyer",
      shortEn: "Head",
      titleHi: "पावरप्ले के तूफानी बल्लेबाज़",
      shortHi: "हेड",
      titleAs: "fearless powerplay destroyer",
      shortAs: "Head",
    },
    "yashasvi jaiswal": {
      titleEn: "the rising young superstar",
      shortEn: "Jaiswal",
      titleHi: "युवा सुपरस्टार",
      shortHi: "जायसवाल",
      titleAs: "rising young superstar",
      shortAs: "Jaiswal",
    },
    "sanju samson": {
      titleEn: "the stylish captain-keeper",
      shortEn: "Sanju",
      titleHi: "स्टाइलिश कप्तान और विकेटकीपर",
      shortHi: "संजू",
      titleAs: "stylish captain-keeper",
      shortAs: "Sanju",
    },
    "andre russell": {
      titleEn: "Russell Muscle, the ultimate finisher",
      shortEn: "Dre Russ",
      titleHi: "रसेल मसल, सबसे बड़े फिनिशर",
      shortHi: "रसेल",
      titleAs: "Russell Muscle, the ultimate finisher",
      shortAs: "Dre Russ",
    },
    "sunil narine": {
      titleEn: "the mystery spinner and MVP",
      shortEn: "Narine",
      titleHi: "मिस्ट्री स्पिनर",
      shortHi: "नरेन",
      titleAs: "mystery spinner",
      shortAs: "Narine",
    },
  };

  function buildPlayerIntroScript(p) {
    if (!p) return null;
    const name = String(p.name || "Next Player").trim();
    const key = name.toLowerCase();
    const star = STAR_INTROS[key];
    const baseEn = formatCrSpeech(p.base_price_cr, "en");
    const baseHi = formatCrSpeech(p.base_price_cr, "hi");
    const baseAs = formatCrSpeech(p.base_price_cr, "hi", true);
    const sLbl = SET_LABELS[p.auction_set] || p.auction_set || "auction";

    if (star) {
      return {
        en: `Ladies and gentlemen, our next player is ${star.titleEn}, ${name.toUpperCase()}! His base price is ${baseEn}! Who will start the bidding at ${baseEn}?`,
        hi: `देवियों और सज्जनों, हमारे अगले खिलाड़ी हैं ${star.titleHi}, ${name}! इनका बेस प्राइस है ${baseHi}! कौन लगाएगा पहली बोली ${baseHi} से?`,
        as: `Ladies and gentlemen, hamare agle khiladi hain ${star.titleAs}, ${name}! Inka base price hai ${baseAs}! Kaun start karega boli ${baseAs} se?`,
      };
    }
    return {
      en: `Ladies and gentlemen, our next player in the ${sLbl} is ${name}! His base price is ${baseEn}! Who will start the bidding at ${baseEn}?`,
      hi: `देवियों और सज्जनों, ${sLbl} से हमारे अगले खिलाड़ी हैं ${name}! इनका बेस प्राइस है ${baseHi}! कौन लगाएगा पहली बोली ${baseHi} से?`,
      as: `Ladies and gentlemen, ${sLbl} se hamare agle khiladi hain ${name}! Inka base price hai ${baseAs}! Kaun shuru karega boli ${baseAs} se?`,
    };
  }

  function buildBidCallScript(ev, currentPlayer, nextBidCr, bidderPurseLeft = null) {
    const teamSpoken = ev.team_short || ev.team_name;
    const teamFull = ev.team_name || ev.team_short;
    const amtEn = formatCrSpeech(ev.amount_cr, "en");
    const amtHi = formatCrSpeech(ev.amount_cr, "hi");
    const amtAs = formatCrSpeech(ev.amount_cr, "hi", true);
    const hasNext = nextBidCr !== null && nextBidCr !== undefined && Number(nextBidCr) > Number(ev.amount_cr);
    const nxtEn = hasNext ? formatCrSpeech(nextBidCr, "en") : "";
    const nxtHi = hasNext ? formatCrSpeech(nextBidCr, "hi") : "";
    const nxtAs = hasNext ? formatCrSpeech(nextBidCr, "hi", true) : "";

    const hasPurse = bidderPurseLeft !== null && bidderPurseLeft !== undefined && Number.isFinite(Number(bidderPurseLeft));
    const purseEn = hasPurse ? formatCrSpeech(bidderPurseLeft, "en") : "";
    const purseHi = hasPurse ? formatCrSpeech(bidderPurseLeft, "hi") : "";
    const purseAs = hasPurse ? formatCrSpeech(bidderPurseLeft, "hi", true) : "";
    const pSuffixEn = hasPurse ? ` ${teamSpoken} has ${purseEn} left.` : "";
    const pSuffixHi = hasPurse ? ` ${teamSpoken} के पास ${purseHi} शेष।` : "";
    const pSuffixAs = hasPurse ? ` ${teamSpoken} ke paas ${purseAs} bache.` : "";

    const pKey = currentPlayer ? String(currentPlayer.name || "").trim().toLowerCase() : "";
    const star = STAR_INTROS[pKey];
    const targetEn = star ? star.shortEn : (currentPlayer ? currentPlayer.name : "this player");
    const targetHi = star ? star.shortHi : (currentPlayer ? currentPlayer.name : "इस खिलाड़ी");
    const targetAs = star ? star.shortAs : (currentPlayer ? currentPlayer.name : "is khiladi");

    if (ev.is_big_bid) {
      return {
        en: hasNext
          ? `Big jump! ${amtEn} from ${teamFull}!${pSuffixEn} Do I hear ${nxtEn}?`
          : `Big jump! ${amtEn} from ${teamFull}!${pSuffixEn} Any further bids?`,
        hi: hasNext
          ? `ज़बरदस्त बड़ी बोली! ${amtHi}, ${teamFull} से!${pSuffixHi} क्या ${nxtHi} आएगी?`
          : `ज़बरदस्त बड़ी बोली! ${amtHi}, ${teamFull} से!${pSuffixHi} कोई और बोली?`,
        as: hasNext
          ? `Zabardast badi boli! ${amtAs} from ${teamFull}!${pSuffixAs} Kya ${nxtAs} aayegi?`
          : `Zabardast badi boli! ${amtAs} from ${teamFull}!${pSuffixAs} Koi aur boli?`,
      };
    }

    const cnt = Number(ev.bid_count || 1);
    if (cnt === 1) {
      return {
        en: hasNext
          ? `Opening bid! ${amtEn} from ${teamFull} for ${targetEn}! Do I hear ${nxtEn}?`
          : `Opening bid! ${amtEn} from ${teamFull} for ${targetEn}!`,
        hi: hasNext
          ? `पहली बोली! ${targetHi} के लिए ${amtHi}, ${teamFull} से! क्या ${nxtHi} लगेगी?`
          : `पहली बोली! ${targetHi} के लिए ${amtHi}, ${teamFull} से!`,
        as: hasNext
          ? `Pehli boli! ${targetAs} ke liye ${amtAs}, ${teamFull} se! Kya ${nxtAs} lagegi?`
          : `Pehli boli! ${targetAs} ke liye ${amtAs}, ${teamFull} se!`,
      };
    }
    if (ev.is_bidding_war && cnt >= 4 && cnt % 2 === 0) {
      return {
        en: hasNext
          ? `Bidding war! ${amtEn} from ${teamSpoken}!${pSuffixEn} Next ${nxtEn}?`
          : `Bidding war! ${amtEn} from ${teamSpoken}!${pSuffixEn} Any more bids?`,
        hi: hasNext
          ? `बिडिंग वॉर जारी! ${amtHi}, ${teamSpoken} से!${pSuffixHi} अगली बोली ${nxtHi}?`
          : `बिडिंग वॉर जारी! ${amtHi}, ${teamSpoken} से!${pSuffixHi} कोई और बोली?`,
        as: hasNext
          ? `Bidding war jaari! ${amtAs}, ${teamSpoken} se!${pSuffixAs} Agli boli ${nxtAs}?`
          : `Bidding war jaari! ${amtAs}, ${teamSpoken} se!${pSuffixAs} Koi aur boli?`,
      };
    }

    if (hasNext) {
      return {
        en: `${amtEn} from ${teamSpoken}!${cnt % 3 === 0 ? pSuffixEn : ""} Next ${nxtEn}?`,
        hi: `${amtHi}, ${teamSpoken} से!${cnt % 3 === 0 ? pSuffixHi : ""} अगली ${nxtHi}?`,
        as: `${amtAs}, ${teamSpoken} se!${cnt % 3 === 0 ? pSuffixAs : ""} Agli ${nxtAs}?`,
      };
    }
    return {
      en: `${amtEn} from ${teamSpoken}!${pSuffixEn} Any further bids?`,
      hi: `${amtHi}, ${teamSpoken} से!${pSuffixHi} कोई और बोली?`,
      as: `${amtAs}, ${teamSpoken} se!${pSuffixAs} Koi aur boli?`,
    };
  }

  function updateAuctioneerCaption(text) {
    const bar = $("auctioneerCaptionBar");
    const txt = $("auctioneerCaptionText");
    if (!bar || !txt) return;
    if (!text) {
      bar.classList.add("hidden");
      return;
    }
    txt.textContent = text;
    bar.classList.remove("hidden");
  }

  function pumpSpeechQueue() {
    if (speechActive || !speechQueue.length || state.voiceLang === "off" || !("speechSynthesis" in window)) {
      return;
    }
    const item = speechQueue.shift();
    if (!item || !item.text) return;
    speechActive = true;
    try {
      window.speechSynthesis.resume();
      const utter = new SpeechSynthesisUtterance(item.text);
      const voice = item.nativeHiVoice || pickFemaleVoice("en");
      if (voice) utter.voice = voice;
      utter.lang = item.nativeHiVoice
        ? (item.nativeHiVoice.lang || "hi-IN")
        : ((voice && voice.lang) || "en-IN");
      utter.pitch = item.useHi ? 1.05 : 1.07;
      utter.rate = item.useHi ? 0.99 : 1.04;
      utter.volume = 1.0;
      window.__awaUtter = utter;
      const done = () => {
        if (window.__awaUtter === utter) window.__awaUtter = null;
        speechActive = false;
        setTimeout(pumpSpeechQueue, 70);
      };
      utter.onend = done;
      utter.onerror = done;
      window.speechSynthesis.speak(utter);
    } catch {
      speechActive = false;
    }
  }

  function speakAuctioneer(enText, hiText = null, interrupt = true, hiAsciiText = null) {
    const mode = state.voiceLang || "both";
    const isBoth = mode === "both";
    const useHiOnly = mode === "hi";
    const captionText = isBoth
      ? (hiText ? `${enText}\n${hiText}` : enText)
      : useHiOnly
      ? (hiText || enText)
      : enText;

    if (captionText && mode !== "off") {
      updateAuctioneerCaption(captionText);
    }
    if (mode === "off" || !("speechSynthesis" in window)) {
      if (mode === "off") updateAuctioneerCaption("");
      return;
    }

    const items = [];
    const nativeHiVoice = (useHiOnly || isBoth) ? findHindiVoice() : null;
    if (!useHiOnly && enText) {
      items.push({ text: enText, useHi: false, nativeHiVoice: null });
    }
    if (useHiOnly || isBoth) {
      const hiSpoken = nativeHiVoice ? (hiText || enText) : (hiAsciiText || hiText || enText);
      if (hiSpoken && (!isBoth || hiSpoken !== enText)) {
        items.push({ text: hiSpoken, useHi: true, nativeHiVoice });
      }
    }
    if (!items.length) return;

    try {
      if (interrupt) {
        speechQueue.length = 0;
        speechActive = false;
        if (speakTimer) clearTimeout(speakTimer);
        if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
          window.speechSynthesis.cancel();
        }
        items.forEach((it) => speechQueue.push(it));
        // Short delay prevents Chrome from dropping utterances queued right after cancel()
        speakTimer = setTimeout(pumpSpeechQueue, 40);
      } else {
        items.forEach((it) => speechQueue.push(it));
        if (!speechActive) pumpSpeechQueue();
      }
    } catch {
      // Ignore synthesis errors
    }
  }

  function roleBadgeHtml(role, bowlStyle) {
    if (role === "BAT") return `<span class="badge badge-sky">BAT</span>`;
    if (role === "WK") return `<span class="badge badge-amber">WK</span>`;
    if (role === "ALL") {
      const extra = bowlStyle && bowlStyle !== "NA" ? ` · ${bowlStyle}` : "";
      return `<span class="badge badge-emerald">ALL${esc(extra)}</span>`;
    }
    if (role === "BOWL") {
      if (bowlStyle === "SPIN") return `<span class="badge badge-teal">BOWL · SPIN</span>`;
      return `<span class="badge badge-crimson">BOWL · FAST</span>`;
    }
    return `<span class="badge badge-slate">${esc(role)}</span>`;
  }

  function toast(msg, kind = "info", duration = 3400) {
    const box = $("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(6px)";
      setTimeout(() => el.remove(), 220);
    }, duration);
  }

  function playTone(kind) {
    if (!state.soundEnabled) return;
    try {
      if (!state.audioCtx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        state.audioCtx = new AC();
      }
      const ctx = state.audioCtx;
      if (ctx.state === "suspended") ctx.resume().catch(() => {});
      const now = ctx.currentTime;

      const beep = (freq, start, dur, type = "triangle", gainVal = 0.08) => {
        const osc = ctx.createOscillator();
        const g = ctx.createGain();
        osc.type = type;
        osc.frequency.setValueAtTime(freq, now + start);
        g.gain.setValueAtTime(gainVal, now + start);
        g.gain.exponentialRampToValueAtTime(0.001, now + start + dur);
        osc.connect(g);
        g.connect(ctx.destination);
        osc.start(now + start);
        osc.stop(now + start + dur);
      };

      if (kind === "tap") {
        // Subtle crisp tactile click feel
        beep(920, 0, 0.025, "triangle", 0.032);
        beep(340, 0.005, 0.02, "sine", 0.024);
      } else if (kind === "paddle") {
        beep(440, 0, 0.06, "triangle", 0.06);
        beep(740, 0.02, 0.08, "triangle", 0.07);
      } else if (kind === "bid") {
        beep(660, 0, 0.09, "triangle", 0.065);
      } else if (kind === "sold") {
        beep(180, 0, 0.12, "square", 0.09);
        beep(523.25, 0.08, 0.16, "triangle", 0.08);
        beep(659.25, 0.2, 0.18, "triangle", 0.08);
        beep(783.99, 0.34, 0.28, "triangle", 0.095);
      } else if (kind === "unsold") {
        beep(240, 0, 0.18, "sawtooth", 0.05);
        beep(175, 0.16, 0.28, "sawtooth", 0.05);
      } else if (kind === "siren") {
        // 4-cycle oscillating low-purse emergency siren
        for (let i = 0; i < 4; i++) {
          const t0 = now + i * 0.44;
          const osc = ctx.createOscillator();
          const g = ctx.createGain();
          osc.type = "sawtooth";
          osc.frequency.setValueAtTime(640, t0);
          osc.frequency.linearRampToValueAtTime(1020, t0 + 0.2);
          osc.frequency.linearRampToValueAtTime(640, t0 + 0.4);
          g.gain.setValueAtTime(0.001, t0);
          g.gain.linearRampToValueAtTime(0.065, t0 + 0.04);
          g.gain.setValueAtTime(0.065, t0 + 0.34);
          g.gain.exponentialRampToValueAtTime(0.001, t0 + 0.42);
          osc.connect(g);
          g.connect(ctx.destination);
          osc.start(t0);
          osc.stop(t0 + 0.43);
        }
      }
    } catch {
      // Ignore audio errors
    }
  }

  function clearLowPurseTimers() {
    (state.lowPurseTimers || []).forEach((t) => clearTimeout(t));
    state.lowPurseTimers = [];
  }

  function triggerLowPurseAlert(team) {
    if (!team) return;
    const msg = `LOW PURSE ALERT! ${team.short_name} has only ${fmtCr(team.remaining_purse_cr)} left!`;
    const banner = $("lowPurseAlertBanner");
    if (banner) {
      $("lowPurseAlertTitle").textContent = `LOW PURSE SIREN — ${team.short_name}`;
      $("lowPurseAlertMsg").textContent = `Only ${fmtCr(team.remaining_purse_cr)} left (${team.squad_count}/${team.max_players} players). Bid carefully!`;
      $("lowPurseAlertPulseCount").textContent = "ALERT 1/4";
      banner.classList.remove("hidden", "siren-flash");
      void banner.offsetWidth;
      banner.classList.add("siren-flash");
    }
    clearLowPurseTimers();
    playTone("siren");
    haptic([120, 70, 120, 70, 120, 70, 180]);
    toast(`🚨 ${msg} (1/4)`, "siren", 4200);
    // Notify 4 times cleanly as requested
    [1, 2, 3].forEach((n) => {
      const tid = setTimeout(() => {
        if ($("lowPurseAlertPulseCount")) {
          $("lowPurseAlertPulseCount").textContent = `ALERT ${n + 1}/4`;
        }
        toast(`🚨 ${msg} (${n + 1}/4)`, "siren", 3400);
      }, n * 1650);
      state.lowPurseTimers.push(tid);
    });
    speakAuctioneer(
      `Warning! Low purse alert for ${team.name}. Only ${formatCrSpeech(team.remaining_purse_cr, "en")} left!`,
      `सावधान! ${team.name} का पर्स बहुत कम बचा है। सिर्फ ${formatCrSpeech(team.remaining_purse_cr, "hi")} बाकी हैं!`,
      false,
      `Savdhan! ${team.name} ka purse bahut kam bacha hai. Sirf ${formatCrSpeech(team.remaining_purse_cr, "hi", true)} baki hai!`
    );
  }

  function installTactileFeedback() {
    document.addEventListener(
      "pointerdown",
      (e) => {
        unlockAudioAndVoice();
        const btn = e.target.closest(
          ".btn, .bid-paddle, .mobile-bid-btn, .team-pick, .arena-corner-btn, .mode-option, .squad-tab, .tab-btn, .room-chip, .saved-room, .seat-card"
        );
        if (!btn || btn.disabled) return;
        // Ripple wave centered at actual touch point
        const rect = btn.getBoundingClientRect();
        const size = Math.max(rect.width, rect.height);
        const wave = document.createElement("span");
        wave.className = "ripple-wave";
        wave.style.width = `${size}px`;
        wave.style.height = `${size}px`;
        wave.style.left = `${e.clientX - rect.left - size / 2}px`;
        wave.style.top = `${e.clientY - rect.top - size / 2}px`;
        btn.appendChild(wave);
        setTimeout(() => wave.remove(), 460);

        if (btn.classList.contains("bid-paddle") || btn.classList.contains("mobile-bid-btn")) {
          haptic(26);
          playTone("paddle");
        } else {
          haptic(12);
          playTone("tap");
        }
      },
      { passive: true }
    );
  }

  async function api(url, options = {}) {
    const opts = {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const res = await fetch(url, opts);
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      const msg = (data && (data.detail || data.error)) || `Request failed (${res.status})`;
      throw new Error(msg);
    }
    return data;
  }

  const fmtOsRatio = (cnt, maxOs) =>
    maxOs === null || maxOs === undefined ? `${cnt || 0}/∞` : `${cnt || 0}/${maxOs}`;
  const isOsFull = (cnt, maxOs) =>
    maxOs !== null && maxOs !== undefined && Number(cnt || 0) >= Number(maxOs);
  const fmtOsLimitText = (maxOs) =>
    maxOs === null || maxOs === undefined ? "No OS limit" : `max ${maxOs} OS`;

  const MODE_META = {
    mega:      { label: "Mega Auction",       short: "MEGA", purse: 130, pool: 240, players: "18–25 players", maxOs: 8,    osLabel: "Max 8 OS",    retain: "Retain up to 4" },
    mini:      { label: "Mini Auction",       short: "MINI", purse: 130, pool: 240, players: "14–18 players", maxOs: 8,    osLabel: "Max 8 OS",    retain: "Retain & Auction (up to 10)" },
    impact:    { label: "Impact Auction",     short: "IMP",  purse: 110, pool: 180, players: "16 players",    maxOs: 5,    osLabel: "Max 5 OS",    retain: "Fresh Auction (No Retentions)" },
    playing11: { label: "Playing 11 Auction", short: "P11",  purse: 100, pool: 125, players: "11 players",    maxOs: 4,    osLabel: "Max 4 OS",    retain: "Fresh Auction (No Retentions)" },
    playing10: { label: "Playing 10 Auction", short: "P10",  purse: 90,  pool: 110, players: "10 players",    maxOs: 4,    osLabel: "Max 4 OS",    retain: "Fresh Auction (No Retentions)" },
    playing7:  { label: "Playing 7 Auction",  short: "P7",   purse: 80,  pool: 85,  players: "7 players",     maxOs: 3,    osLabel: "Max 3 OS",    retain: "Fresh Auction (No Retentions)" },
    playing5:     { label: "Playing 5 Auction",   short: "P5",     purse: 60, pool: 60,  players: "5 players",  maxOs: null, osLabel: "No OS Limit", retain: "Rapid-Fire (No Retentions)" },
    playing11_40: { label: "Playing 11 (₹40 Cr)", short: "P11·40", purse: 40, pool: 125, players: "11 players", maxOs: 4,    osLabel: "Max 4 OS",    retain: "Budget Draft · ₹2 Cr Marquee" },
    playing12_40: { label: "Playing 12 (₹40 Cr)", short: "P12·40", purse: 40, pool: 150, players: "12 players", maxOs: 4,    osLabel: "Max 4 OS",    retain: "Budget Draft · ₹2 Cr Marquee" },
    impact7_30:   { label: "Impact 7 (₹30 Cr)",   short: "IMP7",   purse: 30, pool: 90,  players: "7 players",  maxOs: 3,    osLabel: "Max 3 OS",    retain: "Budget Impact · ₹2 Cr Marquee" },
  };

  function getModePurse(mode) {
    const s = state.publicSettings;
    if (s && Array.isArray(s.auction_modes)) {
      const m = s.auction_modes.find((x) => x.code === mode);
      if (m && m.purse_cr) return m.purse_cr;
    }
    if (s) {
      if (mode === "mega") return s.mega_purse_cr;
      if (mode === "mini") return s.mini_purse_cr;
    }
    return (MODE_META[mode] || MODE_META.mega).purse;
  }

  function selectCreateMode(mode) {
    const valid = MODE_META[mode] ? mode : "mega";
    state.createMode = valid;
    const meta = MODE_META[valid];
    const purse = getModePurse(valid);

    document.querySelectorAll("[data-pick-mode]").forEach((card) => {
      const active = card.dataset.pickMode === valid;
      card.classList.toggle("selected", active);
      card.setAttribute("aria-checked", active ? "true" : "false");
    });
    if ($("modeSelectedSummary")) {
      $("modeSelectedSummary").innerHTML = `Selected: <strong>${esc(meta.label)}</strong> · ₹${purse} Cr Purse · ${esc(meta.players)} · ${esc(meta.osLabel)} · ${meta.pool} Pool`;
    }

    document.querySelectorAll(".mode-option[data-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === valid);
    });
    if ($("roomPurseDisplay")) {
      $("roomPurseDisplay").innerHTML = `<span>₹${purse} Cr</span><span class="badge badge-gold">FIXED</span>`;
    }
  }

  function pickBestResumableRoom(rooms) {
    const active = (rooms || []).filter((r) => ["paused", "live", "lobby"].includes(r.status));
    if (!active.length) return null;
    const rank = { paused: 0, live: 1, lobby: 2 };
    active.sort((a, b) => (rank[a.status] ?? 9) - (rank[b.status] ?? 9));
    return active[0];
  }

  function renderResumeChoiceUI(rooms) {
    const best = pickBestResumableRoom(rooms);
    state.resumableRoom = best;
    const banner = $("resumeAuctionBanner");
    if (!banner) return best;
    if (!best) {
      banner.classList.add("hidden");
      return null;
    }
    const mInfo = MODE_META[best.auction_type] || MODE_META.mega;
    const statusText = best.status === "paused" ? "PAUSED" : best.status === "live" ? "LIVE" : "LOBBY";
    const statusCls = best.status === "paused" ? "badge-amber" : best.status === "live" ? "badge-emerald" : "badge-gold";
    if ($("resumeBannerLogo")) $("resumeBannerLogo").src = best.my_team_logo || "/static/assets/auction_kings_logo.jpg?v=10";
    if ($("resumeBannerKicker")) {
      $("resumeBannerKicker").textContent = best.status === "paused" ? "Paused Auction Room Ready to Resume" : "Active Auction Room Found";
    }
    if ($("resumeBannerTitle")) $("resumeBannerTitle").textContent = best.name;
    if ($("resumeBannerMeta")) {
      $("resumeBannerMeta").innerHTML =
        `<span class="badge ${statusCls}">${statusText}</span>` +
        `<code class="mono" style="color:var(--gold-bright);">${esc(best.room_code)}</code>` +
        `<span>${esc(mInfo.short)} · ${best.max_players_per_team}</span>` +
        `<span>${best.human_count}/${best.team_count} players · ${esc(best.my_team_short)}</span>`;
    }
    if ($("btnBannerResume")) {
      $("btnBannerResume").textContent = best.status === "paused" ? "Resume Auction" : "Continue Auction";
    }
    banner.classList.remove("hidden");
    return best;
  }

  function openResumeChoiceModal(room, mode = "return") {
    const modal = $("resumeAuctionModal");
    if (!modal || !room) return;
    state.resumableRoom = room;
    state.resumeModalMode = mode;
    const mInfo = MODE_META[room.auction_type] || MODE_META.mega;
    const statusText = room.status === "paused" ? "PAUSED" : room.status === "live" ? "LIVE" : "LOBBY";
    const statusCls = room.status === "paused" ? "badge-amber" : room.status === "live" ? "badge-emerald" : "badge-gold";
    const isResumed = mode === "resumed";

    if ($("resumeAuctionTitle")) {
      $("resumeAuctionTitle").textContent = isResumed ? "Auction Resumed!" : "Resume Your Auction?";
    }
    if ($("resumeAuctionSubtitle")) {
      $("resumeAuctionSubtitle").textContent = isResumed
        ? "Your auction room is live again. Continue this resumed auction or create a new auction room."
        : "You have an unfinished auction room. Continue / resume it or create a new auction.";
    }
    if ($("resumeAuctionBody")) {
      const teamLogo = room.my_team_logo || "/static/assets/auction_kings_logo.jpg?v=10";
      const teamShort = room.my_team_short || "HOST";
      const hum = room.human_count != null ? room.human_count : 1;
      const maxT = room.team_count || 10;
      const maxPl = room.max_players_per_team || "";
      $("resumeAuctionBody").innerHTML = `
        <div class="resume-modal-summary">
          <img src="${esc(teamLogo)}" alt="${esc(teamShort)}">
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <strong style="font-size:15px;">${esc(room.name)}</strong>
              <span class="badge ${statusCls}">${isResumed ? "LIVE" : statusText}</span>
            </div>
            <div class="resume-choice-meta" style="margin-top:4px;">
              <code class="mono" style="color:var(--gold-bright);">${esc(room.room_code)}</code>
              <span>${esc(mInfo.label)}${maxPl ? ` · ${maxPl}` : ""}</span>
              <span>${hum}/${maxT} players</span>
            </div>
          </div>
        </div>`;
    }
    if ($("btnResumeContinue")) {
      $("btnResumeContinue").textContent = isResumed ? "Continue Resumed Auction" : "Continue / Resume Auction";
    }
    if ($("btnResumeCreateNew")) {
      $("btnResumeCreateNew").textContent = "Create New Auction";
    }
    modal.classList.remove("hidden");
  }

  async function refreshResumableRooms(promptIfFound = false) {
    if (!state.user) return null;
    try {
      const res = await api("/api/rooms/mine");
      const best = renderResumeChoiceUI(res.rooms || []);
      if (promptIfFound && best) {
        openResumeChoiceModal(best, "return");
      }
      return best;
    } catch {
      return null;
    }
  }

  function openModeSelect(options = {}) {
    closeWs();
    clearLowPurseTimers();
    state.lowPurseAlertedKey = "";
    state.lowPurseLastRepeatTs = 0;
    state.roomCode = null;
    state.roomState = null;
    if ($("lowPurseAlertBanner")) $("lowPurseAlertBanner").classList.add("hidden");
    selectCreateMode(state.createMode || "mega");
    showView("modes");
    if (!options.skipResumeRefresh) {
      refreshResumableRooms(Boolean(options.promptResume));
    }
  }

  async function refreshLiveStats() {
    try {
      const res = await api("/api/stats/live");
      state.latestLiveStats = res;
      const online = Math.max(1, Number(res.online_players || 0));
      const live = Number(res.live_auctions || 0);
      const text = `${online} Online · ${live} Live`;
      if ($("liveStatsText")) $("liveStatsText").textContent = text;
      if ($("menuLiveStatsText")) $("menuLiveStatsText").textContent = `Online & Live Rooms (${online} · ${live} Live)`;
      if ($("liveStatsModal") && !$("liveStatsModal").classList.contains("hidden")) {
        renderLiveStatsModal(res);
      }
      return res;
    } catch {
      return state.latestLiveStats || null;
    }
  }

  function renderLiveStatsModal(res) {
    const body = $("liveStatsModalBody");
    if (!body) return;
    const data = res || {};
    const online = Math.max(1, Number(data.online_players || 0));
    const liveCount = Number(data.live_auctions || 0);
    const lobbies = Number(data.public_lobbies || 0);
    const registered = Number(data.registered_players || 0);
    const list = Array.isArray(data.live_room_list) ? data.live_room_list : [];

    const roomsHtml = list.length
      ? list
          .map((rm) => {
            const mInfo = MODE_META[rm.auction_type] || MODE_META.mega;
            const actionHtml = rm.is_public && rm.room_code
              ? `<button type="button" class="btn btn-emerald btn-sm" data-live-join="${esc(rm.room_code)}">Join</button>`
              : `<span class="badge badge-slate">Private</span>`;
            return `
              <div class="live-room-row">
                <div class="live-room-info">
                  <strong>${esc(rm.name)}</strong>
                  <div class="live-room-meta">
                    <span class="badge badge-emerald" style="font-size:9px;padding:1px 5px;">LIVE</span>
                    <span>${esc(mInfo.short)} · ${rm.max_players_per_team}</span>
                    <span>${rm.human_count}/${rm.team_count} managers</span>
                    <span>${rm.active_viewers || 0} watching</span>
                  </div>
                </div>
                ${actionHtml}
              </div>`;
          })
          .join("")
      : `<div class="empty-state">No live auction rooms right now. Start one to kick off the action!</div>`;

    body.innerHTML = `
      <div class="live-kpi-grid">
        <div class="live-kpi-card is-live">
          <div class="live-kpi-val">${online}</div>
          <div class="live-kpi-lbl">Online Players Live</div>
        </div>
        <div class="live-kpi-card is-live">
          <div class="live-kpi-val">${liveCount}</div>
          <div class="live-kpi-lbl">Live Auction Rooms</div>
        </div>
        <div class="live-kpi-card">
          <div class="live-kpi-val">${lobbies}</div>
          <div class="live-kpi-lbl">Public Open Lobbies</div>
        </div>
        <div class="live-kpi-card">
          <div class="live-kpi-val">${registered}</div>
          <div class="live-kpi-lbl">Registered Players</div>
        </div>
      </div>
      <div style="font-size:11px;font-weight:800;letter-spacing:0.09em;text-transform:uppercase;color:var(--gold-bright);margin-bottom:8px;">Currently Live Auctions (${liveCount})</div>
      ${roomsHtml}
    `;

    body.querySelectorAll("[data-live-join]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.liveJoin;
        if ($("liveStatsModal")) $("liveStatsModal").classList.add("hidden");
        if (!state.user) {
          if ($("joinRoomCode")) $("joinRoomCode").value = code;
          toast(`Login or Play as Guest to join room ${code}`, "info");
          return;
        }
        await previewAndOpenJoinModal(code, "");
      });
    });
  }

  async function openLiveStatsModal() {
    const modal = $("liveStatsModal");
    if (!modal) return;
    modal.classList.remove("hidden");
    renderLiveStatsModal(state.latestLiveStats || { online_players: 1, live_auctions: 0, live_room_list: [] });
    const fresh = await refreshLiveStats();
    if (fresh) renderLiveStatsModal(fresh);
  }

  function launchFireworks() {
    const canvas = $("fireworksCanvas");
    if (!canvas) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resize();
    canvas.classList.remove("hidden");

    const colors = ["#fbbf24", "#f59e0b", "#34d399", "#38bdf8", "#f43f5e", "#a78bfa", "#ffffff"];
    const particles = [];
    const spawnBurst = (cx, cy, count = 55) => {
      for (let i = 0; i < count; i++) {
        const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.25;
        const speed = 2.2 + Math.random() * 5.8;
        particles.push({
          x: cx,
          y: cy,
          vx: Math.cos(angle) * speed,
          vy: Math.sin(angle) * speed - 0.6,
          alpha: 1,
          decay: 0.012 + Math.random() * 0.012,
          size: 2 + Math.random() * 3.2,
          color: colors[Math.floor(Math.random() * colors.length)],
          gravity: 0.075 + Math.random() * 0.04,
        });
      }
    };

    const w = canvas.width;
    const h = canvas.height;
    const bursts = [
      [0, w * 0.25, h * 0.30, 56],
      [250, w * 0.75, h * 0.28, 56],
      [550, w * 0.50, h * 0.22, 72],
      [950, w * 0.30, h * 0.42, 52],
      [1300, w * 0.70, h * 0.40, 52],
      [1800, w * 0.50, h * 0.30, 72],
      [2400, w * 0.22, h * 0.26, 48],
      [2750, w * 0.78, h * 0.26, 48],
    ];
    bursts.forEach(([delay, bx, by, cnt]) => {
      setTimeout(() => spawnBurst(bx, by, cnt), delay);
    });

    if (state.fireworksRaf) cancelAnimationFrame(state.fireworksRaf);
    const startTs = performance.now();
    const tick = (now) => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (let i = particles.length - 1; i >= 0; i--) {
        const pt = particles[i];
        pt.x += pt.vx;
        pt.y += pt.vy;
        pt.vy += pt.gravity;
        pt.vx *= 0.985;
        pt.alpha -= pt.decay;
        if (pt.alpha <= 0.02) {
          particles.splice(i, 1);
          continue;
        }
        ctx.globalAlpha = pt.alpha;
        ctx.fillStyle = pt.color;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, pt.size, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      if (particles.length > 0 || now - startTs < 3100) {
        state.fireworksRaf = requestAnimationFrame(tick);
      } else {
        canvas.classList.add("hidden");
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        state.fireworksRaf = null;
      }
    };
    state.fireworksRaf = requestAnimationFrame(tick);
  }

  function syncMenuVisibility(viewName) {
    const authed = Boolean(state.user);
    const inRoom = viewName === "room" && Boolean(state.roomState);
    const isHost = inRoom && state.user && state.roomState.room.host_user_id === state.user.id;
    const isLiveOrDone = inRoom && state.roomState.room.status !== "lobby";
    const toggle = (id, show) => { if ($(id)) $(id).classList.toggle("hidden", !show); };
    toggle("menuUserCard", authed);
    if (authed) {
      if ($("menuUserName")) $("menuUserName").textContent = state.user.display_name;
      if ($("menuUserMobile")) $("menuUserMobile").textContent = state.user.mobile_masked;
    }
    toggle("menuBigBidBox", inRoom && isLiveOrDone && state.roomState.room.status !== "completed");
    toggle("btnMenuPurses", inRoom);
    toggle("btnMenuShare", inRoom);
    toggle("btnMenuPause", isHost && isLiveOrDone && state.roomState.room.status !== "completed");
    if ($("btnMenuPause") && inRoom) {
      $("btnMenuPause").textContent = state.roomState.phase === "paused" ? "Resume Auction (Host)" : "Pause Auction (Host)";
    }
    toggle("btnMenuToggleAiBid", isHost && inRoom && state.roomState.room.status !== "completed");
    if ($("btnMenuToggleAiBid") && inRoom && state.roomState.room) {
      const aiOn = state.roomState.room.ai_bidding_enabled !== false;
      $("btnMenuToggleAiBid").textContent = aiOn ? "AI Team Bid: YES (Tap to turn NO)" : "AI Team Bid: NO (Tap to turn YES)";
    }
    toggle("btnMenuEndAuction", isHost && isLiveOrDone && state.roomState.room.status !== "completed");
    toggle("btnMenuExportPdf", isLiveOrDone);
    toggle("btnMenuExportDocx", isLiveOrDone);
    toggle("btnMenuBack", viewName === "room");
    toggle("btnMenuChangeMode", authed && viewName !== "modes");
    toggle("btnMenuExit", authed);
    if ($("menuVoiceSelect")) $("menuVoiceSelect").value = state.voiceLang;
    if ($("btnMenuSound")) $("btnMenuSound").textContent = state.soundEnabled ? "Sound: On" : "Sound: Off";
  }

  // ---- View Switching ----
  function showView(viewName) {
    $("viewLogin").classList.toggle("hidden", viewName !== "login");
    if ($("viewModeSelect")) $("viewModeSelect").classList.toggle("hidden", viewName !== "modes");
    $("viewDashboard").classList.toggle("hidden", viewName !== "dashboard");
    $("viewRoom").classList.toggle("hidden", viewName !== "room");
    document.body.classList.toggle("in-room", viewName === "room");

    const authed = Boolean(state.user);
    if ($("userPill")) $("userPill").classList.toggle("hidden", !authed);
    if ($("btnLogout")) $("btnLogout").classList.toggle("hidden", !authed);
    if ($("btnBackDash")) $("btnBackDash").classList.toggle("hidden", viewName !== "room");
    if ($("topbarRoomInfo")) $("topbarRoomInfo").classList.toggle("hidden", viewName !== "room");
    if ($("btnTestVoice")) {
      $("btnTestVoice").classList.toggle("hidden", viewName !== "room");
    }
    if (viewName !== "room") {
      $("mobileBidBar").classList.add("hidden");
      $("mobileBidBar").classList.remove("active-bar");
      document.body.classList.remove("has-mobile-bid-bar");
    }

    if (authed) {
      if ($("userDisplayName")) $("userDisplayName").textContent = state.user.display_name;
      if ($("userMobileMasked")) $("userMobileMasked").textContent = state.user.mobile_masked;
      if ($("dashManagerName")) $("dashManagerName").textContent = state.user.display_name;
    }
    syncMenuVisibility(viewName);
  }

  // ---- Initial Load ----
  async function init() {
    installTactileFeedback();
    bindEvents();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
    refreshLiveStats();
    if (state.liveStatsTimer) clearInterval(state.liveStatsTimer);
    state.liveStatsTimer = setInterval(refreshLiveStats, 15000);

    // Prefill invite link room code (?room=CODE)
    const params = new URLSearchParams(window.location.search);
    const inviteCode = (params.get("room") || "").trim().toUpperCase();
    if (inviteCode && $("joinRoomCode")) {
      $("joinRoomCode").value = inviteCode;
    }

    try {
      const [settings, teamsRes, me] = await Promise.all([
        api("/api/settings/public"),
        api("/api/teams"),
        api("/api/auth/me"),
      ]);
      state.publicSettings = settings;
      state.teams = teamsRes.teams || [];
      if (state.teams.length > 0 && !state.selectedCreateTeamId) {
        state.selectedCreateTeamId = state.teams[0].id;
      }
      renderPublicMeta();
      renderLandingCrests();
      renderCreateTeamPicker();

      if (me.authenticated && me.user) {
        state.user = me.user;
        if (inviteCode) {
          await openDashboard();
          toast(`Invite detected for Room ${inviteCode} — enter password (if private) and join!`, "info");
        } else {
          openModeSelect({ promptResume: true });
        }
      } else {
        showView("login");
      }
    } catch (err) {
      toast(err.message || "Failed to load application", "error");
      showView("login");
    }
  }

  function renderPublicMeta() {
    const s = state.publicSettings;
    if (!s) return;
    const megaMin = s.mega_min_players || 18;
    const miniMin = s.mini_min_players || 14;
    if ($("specMegaMax")) $("specMegaMax").textContent = `${megaMin}–${s.mega_max_players}`;
    if ($("specMiniMax")) $("specMiniMax").textContent = `${miniMin}–${s.mini_max_players}`;
    if ($("specPlayerCount")) $("specPlayerCount").textContent = s.counts.players;
    if ($("specTeamCount")) $("specTeamCount").textContent = s.counts.teams;
    if ($("dashMegaRule")) $("dashMegaRule").textContent = `${megaMin}–${s.mega_max_players} Players · ₹${s.mega_purse_cr} Cr`;
    if ($("dashMiniRule")) $("dashMiniRule").textContent = `${miniMin}–${s.mini_max_players} Players · ₹${s.mini_purse_cr} Cr`;
    if ($("dashPlayersCount")) $("dashPlayersCount").textContent = `${s.counts.players} Players`;
    if ($("modeMegaBtn")) $("modeMegaBtn").querySelector("span").textContent = `₹${s.mega_purse_cr} Cr · ${megaMin}–${s.mega_max_players} · 240 pool`;
    if ($("modeMiniBtn")) $("modeMiniBtn").querySelector("span").textContent = `₹${s.mini_purse_cr} Cr · ${miniMin}–${s.mini_max_players} · 240 pool`;
    if ($("modeImpactBtn")) $("modeImpactBtn").querySelector("span").textContent = `₹110 Cr · 16 · 180 pool`;
    if ($("modeP11Btn")) $("modeP11Btn").querySelector("span").textContent = `₹${s.playing11_purse_cr || 100} Cr · 11 · 125 pool`;
    if ($("modeP10Btn")) $("modeP10Btn").querySelector("span").textContent = `₹90 Cr · 10 · 110 pool`;
    if ($("modeP7Btn")) $("modeP7Btn").querySelector("span").textContent = `₹80 Cr · 7 · 85 pool`;
    if ($("modeP5Btn")) $("modeP5Btn").querySelector("span").textContent = `₹${s.playing5_purse_cr || 60} Cr · 5 · 60 pool`;
    selectCreateMode(state.createMode || "mega");
    if (state.user && !$("createOwnerName").value) $("createOwnerName").value = state.user.display_name;
    if (state.user && !$("joinOwnerName").value) $("joinOwnerName").value = state.user.display_name;
  }

  function renderLandingCrests() {
    const el = $("landingCrests");
    if (!el) return;
    el.innerHTML = state.teams
      .map(
        (t) => `
        <div class="crest-mini" title="${esc(t.name)}">
          <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
          <span>${esc(t.short_name)}</span>
        </div>`
      )
      .join("");
  }

  function renderCreateTeamPicker() {
    const box = $("createTeamPicker");
    box.innerHTML = state.teams
      .map(
        (t) => `
        <button type="button" class="team-pick ${state.selectedCreateTeamId === t.id ? "active" : ""}" data-team-id="${t.id}" aria-label="${esc(t.short_name)} - ${esc(t.name)}" title="${esc(t.name)}">
          <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
          <span>${esc(t.short_name)}</span>
        </button>`
      )
      .join("");

    const selected = state.teams.find((t) => t.id === state.selectedCreateTeamId);
    $("selectedCreateTeamLabel").textContent = selected ? `${selected.short_name} — ${selected.name}` : "Pick a team below";

    box.querySelectorAll(".team-pick").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedCreateTeamId = Number(btn.dataset.teamId);
        renderCreateTeamPicker();
      });
    });
  }

  // ---- Dashboard ----
  async function loadPublicRooms() {
    const wrap = $("publicRoomsList");
    if (!wrap) return;
    try {
      const res = await api("/api/rooms/public");
      const rooms = res.rooms || [];
      if (!rooms.length) {
        wrap.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">No open public rooms right now. Create a Public room above so online players can join!</div>`;
        return;
      }
      wrap.innerHTML = rooms
        .map((r) => {
          const stBadge = r.status === "live" ? `<span class="badge badge-emerald">LIVE</span>` : `<span class="badge badge-gold">OPEN LOBBY</span>`;
          return `
            <div class="saved-room" data-public-room="${esc(r.room_code)}">
              <div class="saved-room-left">
                <div style="min-width:0;">
                  <div class="saved-room-title">${esc(r.name)}</div>
                  <div class="saved-room-meta">
                    <code class="mono" style="color:var(--gold-bright);">${esc(r.room_code)}</code>
                    <span>${esc(r.mode_label)}</span>
                    <span>AI: ${esc(String(r.bot_difficulty || "medium").toUpperCase())}</span>
                    <span>${r.open_slots} slot(s) open</span>
                  </div>
                </div>
              </div>
              <div style="display:flex;flex-direction:column;align-items:flex-end;gap:4px;">
                ${stBadge}
                <span style="font-size:11px;color:var(--emerald-bright);font-weight:700;">Tap to Join →</span>
              </div>
            </div>`;
        })
        .join("");
      wrap.querySelectorAll("[data-public-room]").forEach((el) => {
        el.addEventListener("click", () => {
          previewAndOpenJoinModal(el.dataset.publicRoom, "");
        });
      });
    } catch {
      wrap.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">Unable to load public rooms right now.</div>`;
    }
  }

  async function openDashboard() {
    closeWs();
    clearLowPurseTimers();
    state.lowPurseAlertedKey = "";
    state.lowPurseLastRepeatTs = 0;
    state.roomCode = null;
    state.roomState = null;
    retSelectedTeamId = null;
    retDraftItems = [];
    retFilterMode = "team";
    retSearchQuery = "";
    if ($("lowPurseAlertBanner")) $("lowPurseAlertBanner").classList.add("hidden");
    showView("dashboard");
    try {
      const [teamsRes, settings, roomsRes] = await Promise.all([
        api("/api/teams"),
        api("/api/settings/public"),
        api("/api/rooms/mine"),
      ]);
      state.teams = teamsRes.teams || [];
      state.publicSettings = settings;
      renderPublicMeta();
      renderCreateTeamPicker();
      renderMyRooms(roomsRes.rooms || []);
      await loadPublicRooms();
      refreshLiveStats();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderMyRooms(rooms) {
    renderResumeChoiceUI(rooms || []);
    const wrap = $("myRoomsList");
    if (!rooms.length) {
      wrap.innerHTML = `<div class="empty-state" style="grid-column:1/-1;">No rooms yet. Create a private room or unlock a friend's room with Room ID &amp; password.</div>`;
      return;
    }
    wrap.innerHTML = rooms
      .map((r) => {
        const statusBadge =
          r.status === "live"
            ? `<span class="badge badge-emerald">LIVE</span>`
            : r.status === "completed"
            ? `<span class="badge badge-slate">DONE</span>`
            : r.status === "paused"
            ? `<span class="badge badge-amber">PAUSED</span>`
            : `<span class="badge badge-gold">LOBBY</span>`;
        const actionHint =
          r.status === "paused"
            ? `Resume →`
            : r.status === "live" || r.status === "lobby"
            ? `Continue →`
            : (r.is_host ? "Host" : esc(r.my_team_short));
        const mInfo = MODE_META[r.auction_type] || MODE_META.mega;
        const typeLabel = `${mInfo.short} · ${r.max_players_per_team}`;
        const botText = r.bot_count > 0 ? ` · ${r.bot_count} AI` : "";
        return `
          <div class="saved-room" data-room-code="${esc(r.room_code)}">
            <div class="saved-room-left">
              <img src="${esc(r.my_team_logo)}" alt="${esc(r.my_team_short)}">
              <div style="min-width:0;">
                <div class="saved-room-title">${esc(r.name)}</div>
                <div class="saved-room-meta">
                  <code class="mono" style="color:var(--gold-bright);">${esc(r.room_code)}</code>
                  <span>${esc(typeLabel)}</span>
                  <span>${r.human_count}/${r.team_count} friends${esc(botText)}</span>
                </div>
              </div>
            </div>
            <div style="display:flex;flex-direction:column;align-items:flex-end;gap:4px;">
              ${statusBadge}
              <span style="font-size:11px;font-weight:${r.status === "completed" ? "500" : "700"};color:${r.status === "completed" ? "var(--text-muted)" : "var(--gold-bright)"};">${actionHint}</span>
            </div>
          </div>`;
      })
      .join("");

    wrap.querySelectorAll(".saved-room").forEach((card) => {
      card.addEventListener("click", () => enterRoom(card.dataset.roomCode));
    });
  }

  // ---- Room Connection & WebSocket ----
  async function enterRoom(roomCode) {
    state.roomCode = roomCode.toUpperCase();
    state.lastSoldTickerSig = "";
    showView("room");
    $("topRoomCode").textContent = state.roomCode;
    try {
      const data = await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/state`);
      applyRoomState(data);
      connectWs(state.roomCode);
      startLocalClock();
    } catch (err) {
      toast(err.message, "error");
      await openDashboard();
    }
  }

  function closeWs() {
    if (state.wsRetryTimer) {
      clearTimeout(state.wsRetryTimer);
      state.wsRetryTimer = null;
    }
    if (state.localClockTimer) {
      clearInterval(state.localClockTimer);
      state.localClockTimer = null;
    }
    if (state.ws) {
      try {
        state.ws.onclose = null;
        state.ws.close();
      } catch {
        // ignore
      }
      state.ws = null;
    }
  }

  function connectWs(roomCode) {
    if (state.ws) {
      try {
        state.ws.onclose = null;
        state.ws.close();
      } catch {
        // ignore
      }
    }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/rooms/${encodeURIComponent(roomCode)}`);
    state.ws = ws;

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state" && msg.data) {
          applyRoomState(msg.data);
        }
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      if (state.roomCode === roomCode) {
        state.wsRetryTimer = setTimeout(() => {
          if (state.roomCode === roomCode) connectWs(roomCode);
        }, 2000);
      }
    };
  }

  let lastPollTs = 0;
  let pollInFlight = false;

  async function refreshRoomStateQuiet(code) {
    if (!code || pollInFlight) return;
    pollInFlight = true;
    lastPollTs = Date.now();
    try {
      const data = await api(`/api/rooms/${encodeURIComponent(code)}/state`);
      if (state.roomCode === code) applyRoomState(data);
    } catch {
      // ignore transient network glitches
    } finally {
      pollInFlight = false;
    }
  }

  function startLocalClock() {
    if (state.localClockTimer) clearInterval(state.localClockTimer);
    state.localClockTimer = setInterval(() => {
      const rs = state.roomState;
      if (!rs || !state.roomCode) return;

      const wsOpen = state.ws && state.ws.readyState === WebSocket.OPEN;
      const nowMs = Date.now();

      if (rs.phase === "bidding") {
        const elapsed = Math.max(0, nowMs / 1000 - state.lastServerTs);
        const left = Math.max(0, state.lastTimeLeft - elapsed);
        updateTimerUi(left, rs.room.bid_timer_seconds);

        // Immediately sync with server once clock hits 0s (guarantees SOLD/UNSOLD even if WS lagged!)
        if (left <= 0 && nowMs - lastPollTs > 700) {
          refreshRoomStateQuiet(state.roomCode);
          return;
        }
        // Fallback HTTP poll if WebSocket is disconnected or blocked by proxy
        if (!wsOpen && nowMs - lastPollTs > 1400) {
          refreshRoomStateQuiet(state.roomCode);
        }
      } else if (rs.phase === "hammer_sold" || rs.phase === "hammer_unsold") {
        // Ensure smooth move to the next player even if a WS frame was dropped
        const sinceUpdate = nowMs / 1000 - state.lastServerTs;
        if (sinceUpdate > 4.0 && nowMs - lastPollTs > 1000) {
          refreshRoomStateQuiet(state.roomCode);
        } else if (!wsOpen && nowMs - lastPollTs > 1400) {
          refreshRoomStateQuiet(state.roomCode);
        }
      } else if (!wsOpen && rs.room.status !== "completed" && nowMs - lastPollTs > 2500) {
        refreshRoomStateQuiet(state.roomCode);
      }
    }, 150);
  }

  function updateTimerUi(left, total) {
    const numEl = $("bidTimerNum");
    const barEl = $("bidTimerBar");
    const clamped = Math.max(0, left);
    const pct = total > 0 ? Math.min(100, (clamped / total) * 100) : 0;
    numEl.textContent = `${Math.ceil(clamped)}s`;
    numEl.classList.toggle("urgent", clamped <= 5);
    barEl.style.width = `${pct}%`;
    barEl.classList.toggle("urgent", clamped <= 5);
  }

  function applyRoomState(rs) {
    state.roomState = rs;
    state.lastServerTs = Date.now() / 1000;
    state.lastTimeLeft = Number(rs.time_left || 0);

    // Handle event sound/voice/toast once
    if (rs.event) {
      const key = `${rs.event.kind}:${rs.event.message || ""}:${rs.current_bid_cr || ""}:${rs.counts.sold}:${rs.counts.unsold}`;
      if (key !== state.lastEventKey) {
        state.lastEventKey = key;
        if (rs.event.kind === "auction_start") {
          toast(rs.event.message || "Auction started!", "sold");
          speakAuctioneer(
            "Good evening, ladies and gentlemen! Welcome to Mock IPL Auction with Friends! Get ready for the battle of bids, strategies and big-money signings. Let's begin today's auction!",
            "शुभ संध्या, देवियों और सज्जनों! सबसे बड़े और सबसे रोमांचक क्रिकेट ऑक्शन, मॉक आईपीएल ऑक्शन विद फ्रेंड्स में आपका स्वागत है! बोलियों, रणनीति और बड़ी खरीदारी के महामुकाबले के लिए तैयार हो जाइए। आइए आज का ऑक्शन शुरू करते हैं!",
            true,
            "Good evening, ladies and gentlemen! Sabse bade aur sabse romanchak cricket auction, Mock IPL Auction with Friends mein aapka swagat hai! Boliyon, strategy aur big-money signings ke battle ke liye taiyaar ho jaiye. Aaiye aaj ka auction shuru karte hain!"
          );
          if (rs.phase !== "intro" && rs.current_player) {
            const intro = buildPlayerIntroScript(rs.current_player);
            if (intro) speakAuctioneer(intro.en, intro.hi, false, intro.as);
          }
        } else if (rs.event.kind === "bid") {
          playTone("bid");
          const bidderTeam = rs.teams.find((t) => t.team_id === (rs.event.team_id || rs.highest_team_id));
          const bidderPurse = bidderTeam ? bidderTeam.remaining_purse_cr : null;
          const script = buildBidCallScript(rs.event, rs.current_player, rs.next_bid_cr, bidderPurse);
          speakAuctioneer(script.en, script.hi, true, script.as);
        } else if (rs.event.kind === "sold") {
          playTone("sold");
          haptic([40, 40, 90]);
          toast(rs.event.message, "sold");
          const winnerShort = rs.event.team_short || rs.event.team_name;
          const winnerName = rs.event.team_name || winnerShort;
          const priceEn = formatCrSpeech(rs.event.price_cr, "en");
          const priceHi = formatCrSpeech(rs.event.price_cr, "hi");
          const priceAs = formatCrSpeech(rs.event.price_cr, "hi", true);
          speakAuctioneer(
            `SOLD! ${rs.event.player_name} — To ${winnerName} for ${priceEn}!`,
            `बिक गए! ${rs.event.player_name}, ${winnerName} के नाम, ${priceHi} में!`,
            true,
            `SOLD! ${rs.event.player_name}, ${winnerName} ke naam, ${priceAs} mein!`
          );
        } else if (rs.event.kind === "unsold") {
          playTone("unsold");
          toast(rs.event.message, "error");
          speakAuctioneer(
            `No further bids. ${rs.event.player_name} goes UNSOLD!`,
            `कोई और बोली नहीं। ${rs.event.player_name} अनसोल्ड जाते हैं!`,
            true,
            `Koi aur boli nahi. ${rs.event.player_name} goes UNSOLD!`
          );
        } else if (rs.event.kind === "next_player" && rs.current_player) {
          const intro = buildPlayerIntroScript(rs.current_player);
          if (intro) speakAuctioneer(intro.en, intro.hi, true, intro.as);
        } else if (rs.event.kind === "auction_end" && rs.event.message) {
          toast(rs.event.message, "sold", 5200);
        } else if (rs.event.kind === "info" && rs.event.message) {
          toast(rs.event.message, "info");
          if ((rs.event.message.includes("Judges") || rs.event.message.includes("3 Judges")) && rs.judging && rs.judging.winner) {
            const w = rs.judging.winner;
            speakAuctioneer(
              `The 5 Legend Judges have decided! The champion is ${w.name} with ${w.final_score_display} out of ${w.max_total} points!`,
              `पांच दिग्गज जजों का फैसला आ गया है! विजेता टीम है ${w.name}, ${w.max_total} में से ${w.final_score_display} अंक के साथ!`,
              true,
              `Paanch legend judges ka faisla aa gaya hai! Vijeta team hai ${w.name}, ${w.max_total} mein se ${w.final_score_display} points ke saath!`
            );
          }
        }
      }
    }

    // Call out Going Once / Going Twice once per player
    if (rs.phase === "bidding" && (rs.hammer_text === "GOING ONCE..." || rs.hammer_text === "GOING TWICE...")) {
      const hKey = `${rs.current_player ? rs.current_player.id : 0}:${rs.current_bid_cr}:${rs.hammer_text}`;
      if (hKey !== state.lastSpokenHammer) {
        state.lastSpokenHammer = hKey;
        const once = rs.hammer_text === "GOING ONCE...";
        speakAuctioneer(
          once ? "Going once…" : "Going twice…",
          once ? "एक बार…" : "दो बार…",
          false,
          once ? "Ek baar…" : "Do baar…"
        );
      }
    }

    // Auction Closing Announcement (fires once when auction finishes)
    if (rs.phase === "completed" || rs.room.status === "completed") {
      const cKey = `${rs.room.room_code}:closed:${rs.counts.sold}:${rs.counts.unsold}`;
      if (state.lastCompletedKey !== cKey) {
        state.lastCompletedKey = cKey;
        speakAuctioneer(
          "Ladies and gentlemen, what an incredible auction! Congratulations to all the teams and their owners. The auction is officially CLOSED! The 5-minute Trade Window is open, and our 5 Legend Judges have evaluated every squad!",
          "देवियों और सज्जनों, क्या शानदार ऑक्शन रहा! सभी टीमों और उनके मालिकों को बहुत-बहुत बधाई। ऑक्शन आधिकारिक रूप से समाप्त होता है! पांच मिनट की ट्रेड विंडो खुल गई है और हमारे पांच दिग्गज जजों ने हर टीम को अंक दे दिए हैं!",
          false,
          "Ladies and gentlemen, kya shandaar auction raha! Sabhi teams aur unke owners ko bahut bahut badhai. Auction officially CLOSED hai! 5 minute ka Trade Window khul gaya hai aur 5 Legend Judges ne scores de diye hain!"
        );
      }
    }

    const r = rs.room;
    const isHost = state.user && r.host_user_id === state.user.id;
    const minPl = r.min_players_per_team || (r.auction_type === "mega" ? 18 : 14);
    const modeLabel = minPl === r.max_players_per_team ? `${r.auction_type.toUpperCase()} · ${r.max_players_per_team}` : `${r.auction_type.toUpperCase()} · ${minPl}–${r.max_players_per_team}`;
    $("topRoomCode").textContent = r.room_code;
    $("topAuctionType").textContent = modeLabel;
    $("topLiveBadge").classList.toggle("hidden", r.status !== "live");

    const inLobby = r.status === "lobby";
    $("roomLobbySection").classList.toggle("hidden", !inLobby);
    $("roomLiveSection").classList.toggle("hidden", inLobby);
    if ($("topAuctionType")) {
      $("topAuctionType").classList.toggle("hidden", inLobby);
    }
    if ($("btnTestVoice")) {
      $("btnTestVoice").classList.toggle("hidden", inLobby);
    }
    syncMenuVisibility("room");

    if (inLobby) {
      renderLobby(rs, isHost);
      return;
    }

    // Default squad & judge selectors to my team or first team
    if (!state.selectedSquadTeamId || !rs.teams.some((t) => t.team_id === state.selectedSquadTeamId)) {
      const mine = rs.teams.find((t) => t.user_id === state.user.id);
      state.selectedSquadTeamId = mine ? mine.team_id : (rs.teams[0] ? rs.teams[0].team_id : null);
    }
    if (!state.selectedJudgeTeamId || !rs.teams.some((t) => t.team_id === state.selectedJudgeTeamId)) {
      const mine = rs.teams.find((t) => t.user_id === state.user.id);
      state.selectedJudgeTeamId = mine ? mine.team_id : (rs.teams[0] ? rs.teams[0].team_id : null);
    }

    renderTeamsRibbon(rs);
    renderSetStrip(rs);
    renderWorkflowStrip(rs);
    renderCornerSoldHistory(rs);
    renderSoldMarquee(rs);
    $("tabSoldCount").textContent = rs.counts.sold;
    $("tabUnsoldCount").textContent = rs.counts.unsold;
    renderActiveTab(rs, isHost);
  }

  function renderActiveTab(rs, isHost) {
    if (!rs) return;
    const hostFlag = typeof isHost === "boolean"
      ? isHost
      : Boolean(state.user && rs.room && rs.room.host_user_id === state.user.id);
    const tab = state.activeTab || "stage";
    if (tab === "stage") renderLiveStage(rs, hostFlag);
    else if (tab === "squads") renderSquadsTab(rs);
    else if (tab === "trades") renderTradesTab(rs, hostFlag);
    else if (tab === "judges") renderJudgesTab(rs, hostFlag);
    else if (tab === "sold") renderSoldTab(rs);
    else if (tab === "unsold") renderUnsoldTab(rs, hostFlag);
    else if (tab === "queue") renderQueueTab(rs);
    else renderLiveStage(rs, hostFlag);
  }

  function renderSoldMarquee(rs) {
    const track = $("soldMarqueeTrack");
    if (!track) return;
    const rawHist = Array.isArray(rs.sold_history) ? rs.sold_history.slice() : [];
    // Immediately prepend just-sold player during hammer_sold celebration
    if (rs.phase === "hammer_sold" && rs.current_player && rs.highest_team_short) {
      const cp = rs.current_player;
      const already = rawHist.some((x) => Number(x.id) === Number(cp.id));
      if (!already) {
        rawHist.unshift({
          id: cp.id,
          name: cp.name,
          sold_team_short: rs.highest_team_short,
          sold_team_name: rs.highest_team_name || rs.highest_team_short,
          sold_price_cr: rs.current_bid_cr,
        });
      }
    }
    const sig = rawHist
      .map((pl) => `${pl.id}:${pl.sold_team_short}:${Number(pl.sold_price_cr || 0).toFixed(2)}`)
      .join("|");
    if (sig === state.lastSoldTickerSig && track.children.length >= 2) {
      return;
    }
    state.lastSoldTickerSig = sig;
    if (!rawHist.length) {
      const emptyMsg = `<span class="marquee-item"><span class="mk-dot">●</span> LIVE AUCTION — Sold players, teams &amp; prices scroll here live!</span>`;
      track.innerHTML = `<div class="sold-marquee-group">${emptyMsg}</div><div class="sold-marquee-group" aria-hidden="true">${emptyMsg}</div>`;
      return;
    }
    const itemsHtml = rawHist
      .map((pl) => {
        const teamLabel = pl.sold_team_name && pl.sold_team_name !== pl.sold_team_short
          ? `${pl.sold_team_short} (${pl.sold_team_name})`
          : (pl.sold_team_short || "SOLD");
        return `<span class="marquee-item"><span class="mk-dot">●</span> SOLD: <span class="mk-player">${esc(pl.name)}</span> → <span class="mk-team">${esc(teamLabel)}</span> · <span class="mk-price">${fmtCr(pl.sold_price_cr)}</span></span>`;
      })
      .join("");
    // Keep track duration proportional to count so readability stays crisp
    const dur = Math.max(18, Math.min(55, rawHist.length * 5.5));
    track.style.animationDuration = `${dur}s`;
    track.innerHTML = `<div class="sold-marquee-group">${itemsHtml}</div><div class="sold-marquee-group" aria-hidden="true">${itemsHtml}</div>`;
  }

  function renderWorkflowStrip(rs) {
    const strip = $("workflowStrip");
    if (!strip) return;
    const completed = rs.room.status === "completed" || rs.phase === "completed";
    strip.classList.toggle("hidden", !completed);
    if (!completed) {
      if (state.tradeClockTimer) {
        clearInterval(state.tradeClockTimer);
        state.tradeClockTimer = null;
      }
      return;
    }
    const updateClock = () => {
      const tw = rs.trade_window || {};
      const until = Number(tw.until_ts || 0);
      const secs = until ? Math.max(0, until - Math.floor(Date.now() / 1000)) : 0;
      const mm = String(Math.floor(secs / 60)).padStart(2, "0");
      const ss = String(secs % 60).padStart(2, "0");
      const label = secs > 0 ? `${mm}:${ss}` : "CLOSED";
      const osRule = fmtOsLimitText(rs.room.max_overseas);
      if ($("wfTradeClock")) $("wfTradeClock").textContent = label;
      if ($("tradeTimerBadge")) $("tradeTimerBadge").textContent = label;
      if ($("tradeStatusText")) {
        $("tradeStatusText").textContent = secs > 0
          ? `Trade window is LIVE (${label} left). Swap players or cash between teams (${osRule} enforced).`
          : "The 5-minute Trade Window has closed. Final squads are locked for the 5 Legend Judges verdict.";
      }
      if ($("btnSubmitTrade")) {
        const previewErr = $("tradePreviewBox") && $("tradePreviewBox").classList.contains("is-error");
        const hasPlayer = Boolean(
          ($("tradeGivenPlayer") && $("tradeGivenPlayer").value) ||
          ($("tradeReceivedPlayer") && $("tradeReceivedPlayer").value)
        );
        $("btnSubmitTrade").disabled = secs <= 0 || previewErr || !hasPlayer;
      }
    };
    updateClock();
    if (state.tradeClockTimer) clearInterval(state.tradeClockTimer);
    state.tradeClockTimer = setInterval(updateClock, 1000);
  }

  function renderCornerSoldHistory(rs) {
    const el = $("cornerSoldHistory");
    if (!el) return;
    const hist = rs.sold_history || [];
    if (!hist.length) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden");
    el.innerHTML = hist
      .slice(0, 6)
      .map(
        (pl) => `<span class="sold-chip" title="${esc(pl.name)} → ${esc(pl.sold_team_short)} (${fmtCr(pl.sold_price_cr)})">${esc(pl.name.split(" ").slice(-1)[0])} → <strong>${esc(pl.sold_team_short)}</strong></span>`
      )
      .join("");
  }

  async function removeParticipantByHost(teamId, label) {
    if (!state.roomCode) return;
    if (!window.confirm(`Remove ${label} from this auction room?`)) return;
    try {
      const res = await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/participants/${Number(teamId)}/remove`, {
        method: "POST",
      });
      toast(res.message || "Player removed by host", "info");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderLobby(rs, isHost) {
    const r = rs.room;
    const purseVal = r.purse_override_cr || (rs.teams[0] ? rs.teams[0].initial_purse_cr : 130);
    const minPl = r.min_players_per_team || (r.auction_type === "mega" ? 18 : 14);
    $("lobbyTypeBadge").textContent = minPl === r.max_players_per_team
      ? `${r.auction_type.toUpperCase()} AUCTION · ${r.max_players_per_team} PLAYERS`
      : `${r.auction_type.toUpperCase()} AUCTION · MIN ${minPl} / MAX ${r.max_players_per_team}`;
    if ($("lobbyVisibilityBadge")) {
      $("lobbyVisibilityBadge").textContent = r.is_public ? "PUBLIC ROOM" : "PRIVATE ROOM";
      $("lobbyVisibilityBadge").className = `badge ${r.is_public ? "badge-emerald" : "badge-slate"}`;
    }
    const aiBidOn = r.ai_bidding_enabled !== false;
    if ($("lobbyDifficultyBadge")) {
      $("lobbyDifficultyBadge").textContent = aiBidOn
        ? `AI BID: YES (${String(r.bot_difficulty || "medium").toUpperCase()})`
        : "AI BID: NO (HUMANS ONLY)";
      $("lobbyDifficultyBadge").className = `badge ${aiBidOn ? "badge-emerald" : "badge-crimson"}`;
    }
    const humanTeams = rs.teams.filter((t) => !t.is_bot);
    $("lobbyRoomName").textContent = r.name;
    $("lobbyRoomCode").textContent = r.room_code;
    $("lobbyPurse").textContent = fmtCr(purseVal);
    $("lobbySlotsSummary").textContent = `${humanTeams.length} / ${r.team_count}`;
    if ($("lobbyJoinedCount")) $("lobbyJoinedCount").textContent = String(humanTeams.length);
    if ($("lobbyJoinedCap")) $("lobbyJoinedCap").textContent = String(r.team_count);
    $("lobbyTimer").textContent = `${r.bid_timer_seconds}s`;

    const botWillFill = Math.max(0, r.team_count - humanTeams.length);
    if ($("lobbyBotNotice")) {
      if (botWillFill > 0) {
        $("lobbyBotNotice").textContent = aiBidOn
          ? `${humanTeams.length} player(s) joined. ${botWillFill} open franchise(s) will be handled by AI Bots (${String(r.bot_difficulty || "medium").toUpperCase()}) — AI Bid: YES.`
          : `${humanTeams.length} player(s) joined. ${botWillFill} open franchise(s) will NOT bid — AI Bid: NO (Humans Only).`;
      } else {
        $("lobbyBotNotice").textContent = `All ${r.team_count} franchise slots are filled by friends! Ready to begin.`;
      }
    }

    const startBtn = $("btnStartAuction");
    startBtn.classList.toggle("hidden", !isHost);
    if (isHost) {
      startBtn.textContent =
        botWillFill > 0
          ? (aiBidOn ? `Start Auction (${botWillFill} AI Bots Bid)` : `Start Auction (AI Bid: NO)`)
          : "Start Live Auction";
    }

    if ($("lobbySlotsGrid")) {
      const cards = rs.teams.map((t) => {
        const isMine = t.user_id === state.user.id;
        const isRoomHost = Number(t.user_id) === Number(r.host_user_id);
        const canRemove = isHost && !t.is_bot && !isRoomHost;
        const retInfo = t.retentions && t.retentions.length ? ` · ${t.retentions.length} Retained` : "";
        const roleTag = isRoomHost ? ` <span class="badge badge-gold" style="font-size:8.5px;padding:1px 5px;">HOST</span>` : "";
        return `
          <div class="slot-card filled ${isMine ? "mine" : ""}">
            <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
            <div style="min-width:0;flex:1;">
              <div class="slot-card-top">
                <div style="font-weight:700;font-size:13.5px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(t.short_name)} · ${esc(t.label)}${roleTag}</div>
                ${canRemove ? `<button type="button" class="btn-remove-player" data-remove-team="${t.team_id}" data-remove-name="${esc(t.label)}">Remove</button>` : ""}
              </div>
              <div style="font-size:11.5px;color:var(--text-secondary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.name)}${esc(retInfo)}</div>
              <div class="mono" style="font-size:11px;color:var(--gold-bright);margin-top:2px;">${fmtCr(t.remaining_purse_cr)} left${t.retention_spent_cr > 0 ? ` (-${fmtCr(t.retention_spent_cr)})` : ""}</div>
            </div>
          </div>`;
      });

      for (let i = 0; i < botWillFill; i++) {
        const previewTeam = rs.open_teams[i];
        const logo = previewTeam ? previewTeam.logo_url : "/static/assets/auction_kings_logo.jpg?v=10";
        const label = previewTeam ? previewTeam.short_name : `Slot ${rs.teams.length + i + 1}`;
        cards.push(`
          <div class="slot-card bot-slot">
            <img src="${esc(logo)}" alt="${esc(label)}" style="opacity:0.6;">
            <div>
              <div style="font-weight:600;font-size:13.5px;color:var(--text-secondary);">${esc(label)}</div>
              <div style="font-size:11px;color:var(--text-muted);">Open · Auto AI Bot</div>
            </div>
          </div>`);
      }

      $("lobbySlotsGrid").innerHTML = cards.join("");
      $("lobbySlotsGrid").querySelectorAll("[data-remove-team]").forEach((btn) => {
        btn.addEventListener("click", () => {
          removeParticipantByHost(btn.dataset.removeTeam, btn.dataset.removeName || "this player");
        });
      });
    }
    // Hide mobile bid bar in lobby
    $("mobileBidBar").classList.add("hidden");
    $("mobileBidBar").classList.remove("active-bar");
    document.body.classList.remove("has-mobile-bid-bar");

    renderLobbyRetentions(rs, isHost);
  }

  let catalogPlayersCache = [];
  let retDraftItems = [];
  let retSelectedTeamId = null;
  let retFilterMode = "team"; // 'team' only (All Players toggle removed)
  let retSearchQuery = "";

  async function ensureCatalogPlayers() {
    if (catalogPlayersCache.length) return catalogPlayersCache;
    try {
      const res = await api("/api/players");
      catalogPlayersCache = res.players || [];
    } catch {
      catalogPlayersCache = [];
    }
    return catalogPlayersCache;
  }

  const DEFAULT_MEGA_SLABS = [25, 18, 15, 10];
  const DEFAULT_MINI_SLABS = [25, 18, 15, 10, 10, 10, 8, 5, 5, 5];

  function addRetentionDraftPlayer(pid, rs) {
    if (!rs) return;
    const isMega = rs.room.auction_type === "mega";
    const defaultSlabs = isMega ? DEFAULT_MEGA_SLABS : DEFAULT_MINI_SLABS;
    const rules = rs.retention_rules || { max_retentions: defaultSlabs.length, fixed_slabs: defaultSlabs };
    const slabs = rules.fixed_slabs && rules.fixed_slabs.length ? rules.fixed_slabs : defaultSlabs;
    if (retDraftItems.length >= rules.max_retentions) {
      return toast(`Maximum ${rules.max_retentions} retentions allowed`, "error");
    }
    if (!pid) return toast("Select a player to retain", "error");
    if (retDraftItems.some((x) => Number(x.player_id) === Number(pid))) {
      return toast("Player already added to your retention list", "info");
    }
    const sal = Number(slabs[retDraftItems.length] ?? 5);
    retDraftItems.push({ player_id: pid, salary_cr: sal });
    const isHost = state.user && rs.room.host_user_id === state.user.id;
    renderLobbyRetentions(rs, isHost);
  }

  async function renderLobbyRetentions(rs, isHost) {
    const modeType = rs.room.auction_type;
    const isMega = modeType === "mega";
    const defaultSlabs = isMega ? DEFAULT_MEGA_SLABS : modeType === "mini" ? DEFAULT_MINI_SLABS : [];
    const rules = rs.retention_rules || {
      allow_retentions: defaultSlabs.length > 0,
      max_retentions: defaultSlabs.length,
      fixed_slabs: defaultSlabs,
      retained_player_ids: [],
    };
    const allowRet = rules.allow_retentions !== false && (rules.max_retentions || 0) > 0;
    const retPanel = $("lobbyRetentionPanel");
    const noRetBox = $("lobbyNoRetentionNotice");
    if (retPanel) retPanel.classList.toggle("hidden", !allowRet);
    if (noRetBox) {
      noRetBox.classList.toggle("hidden", allowRet);
      if (!allowRet) {
        const meta = MODE_META[modeType] || { label: "Fresh Auction" };
        noRetBox.innerHTML = `<strong>${esc(meta.label)}</strong> — No retentions! Every team starts with its full <strong>${fmtCr(rs.room.purse_override_cr || getModePurse(modeType))}</strong> purse and buys <strong>${rs.room.max_players_per_team} players</strong> live.`;
      }
    }
    if (!allowRet) return;

    const totalPurse = Number(rs.room.purse_override_cr || (rs.teams[0] ? rs.teams[0].initial_purse_cr : 130));
    const players = await ensureCatalogPlayers();
    const slabs = rules.fixed_slabs && rules.fixed_slabs.length ? rules.fixed_slabs : defaultSlabs;

    if ($("retRuleDesc")) {
      $("retRuleDesc").textContent = isMega
        ? `Mega Purse: ₹${totalPurse} Cr total · Retain up to 4 players (₹25, ₹18, ₹15, ₹10 Cr). Example: 4 = ₹68 Cr → ₹${totalPurse - 68} Cr left; 1 = ₹25 Cr → ₹${totalPurse - 25} Cr left.`
        : `Mini Purse: ₹${totalPurse} Cr total · Retain up to 10 players (₹25, ₹18, ₹15, ₹10, ₹10, ₹10, ₹8, ₹5, ₹5, ₹5 Cr → 10 = ₹111 Cr, ₹${totalPurse - 111} Cr left for auction).`;
    }

    const myTeam = rs.teams.find((t) => t.user_id === state.user.id);
    const editableTeams = isHost ? rs.teams : myTeam ? [myTeam] : [];
    const teamSel = $("retTeamSelect");
    if (!retSelectedTeamId || !editableTeams.some((t) => t.team_id === retSelectedTeamId)) {
      retSelectedTeamId = myTeam ? myTeam.team_id : editableTeams[0] ? editableTeams[0].team_id : null;
      retFilterMode = "team";
      const tObj = rs.teams.find((t) => t.team_id === retSelectedTeamId);
      retDraftItems = tObj && tObj.retentions ? tObj.retentions.map((x) => ({ player_id: x.player_id, salary_cr: x.salary_cr })) : [];
    }
    teamSel.innerHTML = editableTeams
      .map((t) => `<option value="${t.team_id}" ${t.team_id === retSelectedTeamId ? "selected" : ""}>${esc(t.short_name)} — ${esc(t.name)}</option>`)
      .join("");
    teamSel.classList.toggle("ret-team-single", editableTeams.length <= 1);
    teamSel.tabIndex = editableTeams.length <= 1 ? -1 : 0;

    // Both Mega and Mini now use fixed retention salary cap slabs
    if ($("retSalaryField")) $("retSalaryField").classList.add("hidden");

    // Filter available players (exclude retained by OTHER teams or already in draft)
    const activeTeamObj = rs.teams.find((t) => t.team_id === retSelectedTeamId);
    const activeShort = activeTeamObj ? String(activeTeamObj.short_name || "").toUpperCase() : "";
    if (activeTeamObj && $("lobbyOwnerInput")) {
      $("lobbyOwnerInput").value = activeTeamObj.label || "";
    }
    const otherRetained = new Set();
    rs.teams.forEach((t) => {
      if (t.team_id !== retSelectedTeamId) {
        (t.retentions || []).forEach((x) => otherRetained.add(Number(x.player_id)));
      }
    });
    const draftSet = new Set(retDraftItems.map((x) => Number(x.player_id)));
    const allAvail = players.filter((p) => !otherRetained.has(Number(p.id)) && !draftSet.has(Number(p.id)));
    const teamAvail = activeShort
      ? allAvail.filter((p) => String(p.last_year_team || "").toUpperCase() === activeShort)
      : allAvail;

    retFilterMode = "team";
    const btnTeam = $("btnRetFilterTeam");
    const btnAll = $("btnRetFilterAll");
    if (btnTeam) {
      btnTeam.textContent = activeShort ? `${activeShort} Player List` : "Team Player List";
      btnTeam.classList.add("btn-primary");
      btnTeam.classList.remove("btn-ghost");
    }
    if (btnAll) {
      btnAll.textContent = `All Players (${allAvail.length})`;
      btnAll.classList.toggle("btn-primary", retFilterMode === "all");
      btnAll.classList.toggle("btn-ghost", retFilterMode !== "all");
    }

    const basePool = teamAvail;
    const avail = retSearchQuery
      ? basePool.filter(
          (p) =>
            String(p.name || "").toLowerCase().includes(retSearchQuery) ||
            String(p.role || "").toLowerCase().includes(retSearchQuery) ||
            String(p.auction_set || "").toLowerCase().includes(retSearchQuery) ||
            String(p.last_year_team || "").toLowerCase().includes(retSearchQuery)
        )
      : basePool;

    if ($("retPlayerSelect")) {
      $("retPlayerSelect").innerHTML = avail.length
        ? avail.map((p) => `<option value="${p.id}">${esc(p.name)} (${esc(p.role)} · ${esc(p.auction_set)} · ${esc(p.last_year_team || p.country)})</option>`).join("")
        : `<option value="">No players found</option>`;
    }

    // Compute live math with strict fixed slabs for Mega (4) and Mini (10)
    const computedDraft = retDraftItems.map((item, idx) => ({
      ...item,
      salary_cr: Number(slabs[idx] ?? 5),
    }));
    const retCost = Math.round(computedDraft.reduce((acc, x) => acc + x.salary_cr, 0) * 100) / 100;
    const purseLeft = Math.round((totalPurse - retCost) * 100) / 100;

    // Render 4-slot Mega or 10-slot Mini salary cap slab bar
    const slabBar = $("retMegaSlabs");
    if (slabBar) {
      slabBar.classList.remove("hidden");
      slabBar.classList.toggle("mini-slabs", !isMega);
      slabBar.innerHTML = slabs
        .map((amt, idx) => {
          const picked = computedDraft[idx];
          const pl = picked ? players.find((p) => Number(p.id) === Number(picked.player_id)) : null;
          const isNext = !picked && idx === computedDraft.length;
          return `
            <div class="ret-slab-pill ${picked ? "filled" : isNext ? "next" : ""}">
              <div class="slab-num">Retention #${idx + 1}</div>
              <div class="slab-amt">₹${Number(amt).toFixed(0)} Cr</div>
              <div class="slab-who">${picked && pl ? esc(pl.name) : isNext ? "Next slot" : "Open"}</div>
            </div>`;
        })
        .join("");
    }

    $("retSummaryStrip").innerHTML = `
      <div class="ret-metric"><strong>${fmtCr(totalPurse)}</strong><span>Total Purse</span></div>
      <div class="ret-metric"><strong>${computedDraft.length} / ${rules.max_retentions}</strong><span>Retained Players</span></div>
      <div class="ret-metric"><strong>-${fmtCr(retCost)}</strong><span>Retention Deduction</span></div>
      <div class="ret-metric left"><strong>${fmtCr(purseLeft)}</strong><span>Available for Auction</span></div>
    `;

    const listEl = $("retDraftList");
    if (!computedDraft.length) {
      listEl.innerHTML = `<div class="empty-state" style="grid-column:1/-1;padding:16px;">No players retained yet for ${activeShort || "this team"}. Full ${fmtCr(totalPurse)} available for auction.</div>`;
    } else {
      listEl.innerHTML = computedDraft
        .map((item, idx) => {
          const pl = players.find((p) => Number(p.id) === Number(item.player_id)) || { name: `Player #${item.player_id}`, role: "?", photo_url: "/static/assets/players/bat.svg" };
          return `
            <div class="ret-chip">
              <div class="ret-chip-left">
                <img src="${esc(pl.photo_url)}" alt="">
                <div style="min-width:0;">
                  <div style="font-weight:700;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">#${idx + 1} ${esc(pl.name)}</div>
                  <div style="font-size:11px;color:var(--gold-bright);" class="mono">${fmtCr(item.salary_cr)} (Slot ${idx + 1} cap)</div>
                </div>
              </div>
              <button type="button" class="btn btn-danger btn-sm" data-ret-rm="${idx}" style="padding:4px 9px;min-height:30px;">×</button>
            </div>`;
        })
        .join("");

      listEl.querySelectorAll("[data-ret-rm]").forEach((btn) => {
        btn.addEventListener("click", () => {
          retDraftItems.splice(Number(btn.dataset.retRm), 1);
          renderLobbyRetentions(state.roomState, isHost);
        });
      });
    }

    // Visual clickable player list filtered strictly to this team's players
    const poolTitle = $("retPoolTitle");
    const poolCount = $("retPoolCount");
    const poolGrid = $("retAvailableGrid");
    if (poolTitle && poolCount && poolGrid) {
      poolTitle.textContent = activeShort
        ? `${activeShort} Players Available to Retain`
        : "Team Players Available to Retain";
      poolCount.textContent = `${avail.length}`;
      const nextSlotCost = slabs[computedDraft.length] !== undefined ? `₹${Number(slabs[computedDraft.length]).toFixed(0)} Cr` : "Full";
      const slotsFull = computedDraft.length >= rules.max_retentions;

      if (!avail.length) {
        poolGrid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;padding:16px;">No matching ${esc(activeShort || "team")} players found for this search.</div>`;
      } else {
        poolGrid.innerHTML = avail
          .map(
            (p) => `
            <div class="ret-pool-card">
              <div class="ret-pool-left">
                <img src="${esc(p.photo_url || "/static/assets/players/bat.svg")}" alt="${esc(p.name)}">
                <div style="min-width:0;">
                  <div class="ret-pool-name">${esc(p.name)}</div>
                  <div class="ret-pool-meta">${esc(p.role)} · ${esc(p.last_year_team || p.country)} · Base ${fmtCr(p.base_price_cr)}</div>
                </div>
              </div>
              <button type="button" class="btn btn-emerald btn-sm ret-pick-btn" data-ret-pick="${p.id}" ${slotsFull ? "disabled" : ""} style="padding:5px 9px;font-size:11px;min-height:30px;">+ ${esc(nextSlotCost)}</button>
            </div>`
          )
          .join("");

        poolGrid.querySelectorAll("[data-ret-pick]").forEach((btn) => {
          btn.addEventListener("click", () => addRetentionDraftPlayer(Number(btn.dataset.retPick), state.roomState));
        });
      }
    }
  }

  function seatCardHtml(t, slotNum) {
    const rs = state.roomState;
    const isLeading = rs && rs.highest_team_id === t.team_id && rs.phase === "bidding";
    const isMine = t.user_id === state.user.id;
    const isLow = Number(t.remaining_purse_cr) <= LOW_PURSE_THRESHOLD_CR && t.squad_count < t.max_players;
    const isSkipped = Boolean(rs && rs.phase === "bidding" && (rs.skipped_team_ids || []).includes(t.team_id));
    return `
      <div class="seat-card ${isLeading ? "leading" : ""} ${isMine ? "mine" : ""} ${isLow ? "low-purse" : ""} ${isSkipped ? "skipped" : ""}" data-squad-jump="${t.team_id}" title="${esc(t.name)} — ${esc(t.label)}">
        <span class="seat-num">T${slotNum}</span>
        <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
        <div class="seat-info">
          <div class="seat-short">
            <span>${esc(t.short_name)}</span>
            <span class="badge ${t.is_bot ? "badge-slate" : "badge-gold"}" style="font-size:8.5px;padding:1px 4px;">${t.is_bot ? "AI" : isMine ? "YOU" : "P"}</span>
            ${isSkipped ? `<span class="badge badge-slate" style="font-size:7.5px;padding:1px 4px;">SKIP</span>` : isLow ? `<span class="badge badge-amber" style="font-size:7.5px;padding:1px 4px;">LOW</span>` : ""}
          </div>
          <div class="seat-owner">${esc(t.label)}</div>
          <div class="seat-purse">${fmtCr(t.remaining_purse_cr)}</div>
          <div class="seat-count">${t.squad_count}/${t.max_players} players</div>
        </div>
      </div>`;
  }

  const HALL_TABLE_ORDER = ["CSK", "MI", "RCB", "KKR", "RR", "SRH", "DC", "PBKS", "GT", "LSG"];
  const HALL_TABLE_COLORS = {
    CSK: "#f59e0b", MI: "#3b82f6", RCB: "#ef4444", KKR: "#a855f7", RR: "#ec4899",
    SRH: "#f97316", DC: "#2563eb", PBKS: "#dc2626", GT: "#14b8a6", LSG: "#06b6d4",
  };

  function renderHallPaddles(rs) {
    const grid = $("hallTablesGrid");
    if (!grid || !rs) return;
    grid.classList.add("hall-ring-arena");
    const skippedSet = new Set(rs.skipped_team_ids || []);
    const activePhase = rs.phase === "bidding" || rs.phase === "hammer_sold";
    const byCode = new Map(rs.teams.map((t) => [String(t.short_name || "").toUpperCase(), t]));
    const orderedTeams = [];
    HALL_TABLE_ORDER.forEach((c) => {
      if (byCode.has(c)) {
        orderedTeams.push(byCode.get(c));
        byCode.delete(c);
      }
    });
    byCode.forEach((t) => orderedTeams.push(t));

    // Center "Auctioneer" live stage box
    let aucCls = "";
    let aucMain = "Waiting";
    let aucSub = "Auctioneer Ready";
    const hasBid = rs.current_bid_cr !== null && rs.current_bid_cr !== undefined;
    if (rs.phase === "hammer_sold") {
      aucCls = "sold-state";
      aucMain = `SOLD · ${esc(rs.highest_team_short || "")}`;
      aucSub = fmtCr(rs.current_bid_cr);
    } else if (rs.phase === "hammer_unsold") {
      aucMain = "UNSOLD";
      aucSub = rs.current_player ? esc(rs.current_player.name) : "No bids";
    } else if (rs.phase === "paused") {
      aucMain = "PAUSED";
      aucSub = "Host Hold";
    } else if (rs.phase === "completed") {
      aucMain = "CLOSED";
      aucSub = "Auction Complete";
    } else if (rs.phase === "bidding") {
      aucCls = hasBid ? "bidding-state" : "";
      if (rs.hammer_text === "GOING TWICE...") {
        aucMain = "GOING TWICE";
      } else if (rs.hammer_text === "GOING ONCE...") {
        aucMain = "GOING ONCE";
      } else if (hasBid && rs.highest_team_short) {
        aucMain = `${esc(rs.highest_team_short)} LEADS`;
      } else {
        aucMain = "OPEN BID";
      }
      const pCur = hasBid ? rs.current_bid_cr : (rs.current_player ? rs.current_player.base_price_cr : 0);
      aucSub = fmtCr(pCur);
    }

    const total = Math.max(1, orderedTeams.length);
    const rx = 40; // % horizontal radius
    const ry = 36; // % vertical radius
    const cy = 52; // % center Y so 12 o'clock rising paddle never clips top

    const nodesHtml = orderedTeams
      .map((t, idx) => {
        const angleRad = ((-90 + (360 / total) * idx) * Math.PI) / 180;
        const leftPct = (50 + rx * Math.cos(angleRad)).toFixed(2);
        const topPct = (cy + ry * Math.sin(angleRad)).toFixed(2);
        const code = String(t.short_name || "").toUpperCase();
        const slug = code.toLowerCase();
        const color = HALL_TABLE_COLORS[code] || "#d4a22f";
        const isLeading = activePhase && rs.highest_team_id === t.team_id;
        const isSold = rs.phase === "hammer_sold" && rs.highest_team_id === t.team_id;
        const isMine = state.user && t.user_id === state.user.id;
        const isSkipped = rs.phase === "bidding" && skippedSet.has(t.team_id);
        const rawBid = isLeading && rs.current_bid_cr !== null && rs.current_bid_cr !== undefined
          ? Number(rs.current_bid_cr)
          : null;
        const bidShort = rawBid !== null ? `₹${rawBid % 1 === 0 ? rawBid.toFixed(0) : rawBid.toFixed(1)}` : "";
        const purseVal = Number(t.remaining_purse_cr || 0);
        const purseShort = `₹${purseVal % 1 === 0 ? purseVal.toFixed(0) : purseVal.toFixed(1)}Cr`;
        return `
          <button type="button"
            class="hall-table-card ${isLeading ? "leading" : ""} ${isSold ? "sold" : ""} ${isMine ? "mine" : ""} ${isSkipped ? "skipped" : ""}"
            style="--tbl-color:${color};left:${leftPct}%;top:${topPct}%;"
            data-squad-jump="${t.team_id}"
            title="${esc(t.short_name)} — ${esc(t.label)} · Purse ${fmtCr(t.remaining_purse_cr)}">
            ${isLeading ? `
              <span class="hall-paddle hall-paddle-circle up">
                <span class="hall-paddle-circle-disc">
                  <span class="pd-top">${isSold ? "SOLD" : "BID"}</span>
                  <span class="pd-amt">${esc(bidShort)}</span>
                </span>
                <span class="hall-paddle-stick"></span>
              </span>
            ` : ""}
            <span class="hall-circle-ring">
              <img src="/static/assets/tables/${esc(slug)}.jpg?v=17" alt="${esc(code)} Table" class="hall-table-img" loading="eager">
              ${isSkipped ? `<span class="hall-circle-skip">SKIP</span>` : ""}
            </span>
            <span class="hall-circle-meta">
              <span class="hall-circle-code">${esc(code)} ${isMine ? `<span class="hall-circle-tag you">YOU</span>` : `<span class="hall-circle-tag">${t.is_bot ? "AI" : "P"}</span>`}</span>
              <span class="hall-circle-purse">${esc(purseShort)}</span>
            </span>
          </button>`;
      })
      .join("");

    grid.innerHTML = `
      <div class="hall-ring-track" aria-hidden="true"></div>
      <div class="hall-auctioneer-center ${aucCls}">
        <span class="auc-kicker">Auctioneer</span>
        <span class="auc-main">${aucMain}</span>
        <span class="auc-sub">${aucSub}</span>
      </div>
      ${nodesHtml}
    `;
  }

  function renderTeamsRibbon(rs) {
    if ($("cornerSoldCnt")) $("cornerSoldCnt").textContent = rs.counts.sold;
    if ($("cornerUnsoldCnt")) $("cornerUnsoldCnt").textContent = rs.counts.unsold;

    const ribbon = $("teamsRibbon");
    if (ribbon) {
      ribbon.classList.add("hidden");
      ribbon.innerHTML = "";
    }

    renderHallPaddles(rs);

    // Keep single "All Teams" button summary live
    const subEl = $("allTeamsBtnSub");
    if (subEl) {
      const totalBought = rs.teams.reduce((sum, t) => sum + Number(t.squad_count || 0), 0);
      const humansJoined = rs.teams.filter((t) => !t.is_bot).length;
      subEl.textContent = `${humansJoined}/${rs.teams.length} players joined · ${totalBought} sold · Tap for squads & prices`;
    }

    document.querySelectorAll("[data-squad-jump]").forEach((el) => {
      el.addEventListener("click", () => {
        openAllTeamsInfoModal(Number(el.dataset.squadJump));
      });
    });
  }

  function renderSetStrip(rs) {
    const strip = $("setStrip");
    if (!strip) return;
    const activeSet = rs.current_player ? rs.current_player.auction_set : null;
    strip.innerHTML = SET_ORDER.map((sc) => {
      const info = rs.set_progress[sc] || { total: 0, done: 0 };
      if (!info.total) return "";
      const isDone = info.done >= info.total;
      const isAct = activeSet === sc && rs.phase !== "completed";
      return `
        <div class="set-pill ${isAct ? "active" : ""} ${isDone ? "done" : ""}">
          <span>${esc(SET_LABELS[sc] || sc)}</span>
          <strong>${info.done}/${info.total}</strong>
        </div>`;
    }).join("");
  }

  function renderLiveStage(rs, isHost) {
    const introCard = $("auctionIntroCard");
    const isIntro = rs.phase === "intro" && !state.introDismissedLocal;
    if (introCard) {
      introCard.classList.toggle("hidden", !isIntro);
      if (isIntro) {
        const secs = Math.max(0, Number(rs.intro_seconds_left || Math.ceil(rs.time_left || 0)));
        if ($("introCountdownNum")) $("introCountdownNum").textContent = secs > 0 ? `Starts in ${secs}s` : "Starting…";
        if ($("introHintText")) {
          $("introHintText").textContent = isHost
            ? "Host: tap Skip Intro to start Player #1 bidding now for everyone"
            : "Bidding starts automatically after the auctioneer welcome";
        }
        if ($("btnSkipIntro")) $("btnSkipIntro").textContent = isHost ? "Skip Intro (Start Now) →" : "Dismiss";
      }
    }
    if (rs.phase !== "intro") {
      state.introDismissedLocal = false;
    }

    const completed = rs.phase === "completed" || (!rs.current_player && rs.counts.pending === 0);
    $("stagePlayerContent").classList.toggle("hidden", completed);
    $("stageCompletedContent").classList.toggle("hidden", !completed);

    if (completed) {
      $("btnCompleteAccel").classList.toggle("hidden", !(isHost && rs.counts.unsold > 0));
      $("hammerOverlay").classList.add("hidden");
      $("callingOutText").textContent = "COMPLETE";
      $("bidTimerNum").textContent = "0s";
      $("bidTimerBar").style.width = "0%";
    }

    const p = rs.current_player;
    if (p) {
      $("stagePlayerPhoto").src = p.photo_url || "/static/assets/players/marquee.svg";
      $("stagePlayerPhoto").alt = p.name;
      const rawSet = String(p.set_wave_label || SET_LABELS[p.auction_set] || p.auction_set || "");
      const compactTag = rawSet
        .replace(/Marquee\s+Set\s*0?(\d+)/i, "MARQUEE $1")
        .replace(/Batters\s+Set\s*0?(\d+)/i, "BAT $1")
        .replace(/All-?Rounders\s+Set\s*0?(\d+)/i, "ALL $1")
        .replace(/Wicketkeepers\s+Set\s*0?(\d+)/i, "WK $1")
        .replace(/Fast\s+Bowlers\s+Set\s*0?(\d+)/i, "FAST $1")
        .replace(/Spin\s+Bowlers\s+Set\s*0?(\d+)/i, "SPIN $1");
      $("stagePlayerSet").textContent = compactTag.toUpperCase();
      $("stagePlayerName").textContent = p.name;
      $("stagePlayerCountry").textContent = p.country;
      $("stageLastTeam").textContent = `Last Year: ${p.last_year_team || "N/A"}`;
      $("stageBasePrice").textContent = fmtCr(p.base_price_cr);

      $("stagePlayerBadges").innerHTML = `
        ${roleBadgeHtml(p.role, p.bowl_style)}
        <span class="badge ${p.is_overseas ? "badge-os" : "badge-slate"}">${p.is_overseas ? "OS" : "IND"}</span>
        ${p.round_num > 1 ? `<span class="badge badge-gold">Accelerated Rd ${p.round_num}</span>` : ""}
      `;
      if ($("stagePlayerStrength")) {
        if (p.strength) {
          $("stagePlayerStrength").textContent = p.strength;
          $("stagePlayerStrength").classList.remove("hidden");
        } else {
          $("stagePlayerStrength").classList.add("hidden");
        }
      }
      if ($("stagePlayerWave")) {
        if (p.set_wave_label) {
          $("stagePlayerWave").textContent = p.set_wave_label;
          $("stagePlayerWave").classList.remove("hidden");
        } else {
          $("stagePlayerWave").classList.add("hidden");
        }
      }
      if ($("stagePotentialRow")) {
        const bp = p.bat_potential;
        const bw = p.bowl_potential;
        if (bp != null && bw != null) {
          $("stagePotentialRow").innerHTML =
            `<span class="pot-pill pot-bat">BAT ${Number(bp)}</span>` +
            `<span class="pot-pill pot-bowl">BOWL ${Number(bw)}</span>`;
          $("stagePotentialRow").classList.remove("hidden");
        } else {
          $("stagePotentialRow").classList.add("hidden");
        }
      }

      const st = p.stats || {};
      const statCards = [
        ["Matches", st.matches ?? "-"],
        ["Runs", st.runs ?? 0],
        ["Avg", st.avg ? Number(st.avg).toFixed(1) : "-"],
        ["Strike Rate", st.sr ? Number(st.sr).toFixed(1) : "-"],
        ["Wickets", st.wickets ?? 0],
        ["Economy", st.econ ? Number(st.econ).toFixed(2) : "-"],
        ["Best", st.best || "-"],
        ["Base", `₹${Number(p.base_price_cr).toFixed(2)}Cr`],
      ];
      $("stageStatsGrid").innerHTML = statCards
        .map(
          ([k, v]) => `
          <div class="stat-cell">
            <div class="k">${esc(k)}</div>
            <div class="v">${esc(v)}</div>
          </div>`
        )
        .join("");
      $("stagePlayerNote").textContent = st.note ? `Last season highlight: ${st.note}` : "";
    }

    // Angled circular rubber SOLD / UNSOLD stamp + Sold-to celebration banner
    const ov = $("hammerOverlay");
    const soldBanner = $("soldToBanner");
    const hammerPriceEl = $("hammerPrice");
    if (rs.phase === "hammer_sold") {
      ov.className = "rubber-stamp sold";
      $("hammerStamp").textContent = "SOLD";
      $("hammerSub").textContent = `Sold to ${rs.highest_team_short}`;
      if (hammerPriceEl) hammerPriceEl.textContent = fmtCr(rs.current_bid_cr);
      if (soldBanner) {
        soldBanner.classList.remove("hidden");
        $("soldToBannerText").textContent = `Sold to ${rs.highest_team_short}`;
        $("soldToBannerMeta").textContent = `${p ? p.name + " · " : ""}${fmtCr(rs.current_bid_cr)}`;
      }
    } else if (rs.phase === "hammer_unsold") {
      ov.className = "rubber-stamp unsold";
      $("hammerStamp").textContent = "UNSOLD";
      $("hammerSub").textContent = p ? p.auction_set : "";
      if (hammerPriceEl) hammerPriceEl.textContent = "";
      if (soldBanner) soldBanner.classList.add("hidden");
    } else if (rs.phase === "paused") {
      ov.className = "rubber-stamp paused";
      $("hammerStamp").textContent = "PAUSED";
      $("hammerSub").textContent = "Host Hold";
      if (hammerPriceEl) hammerPriceEl.textContent = "";
      if (soldBanner) soldBanner.classList.add("hidden");
    } else {
      ov.classList.add("hidden");
      if (soldBanner) soldBanner.classList.add("hidden");
    }

    // Timer & calling out
    $("callingOutText").textContent = rs.phase === "bidding" ? rs.hammer_text || "" : "";
    $("timerStatusLabel").textContent = rs.phase === "paused" ? "Paused" : "Bid Clock";
    updateTimerUi(state.lastTimeLeft, rs.room.bid_timer_seconds);

    // Bid amount, increment step, bidding war badge & leader
    const hasBid = rs.current_bid_cr !== null && rs.current_bid_cr !== undefined;
    $("biddingWarBadge").classList.toggle("hidden", !(rs.phase === "bidding" && rs.is_bidding_war));
    const stepEl = $("bidStepLabel");
    if (stepEl) {
      if (rs.bid_step_cr) {
        const stepTxt = rs.bid_step_cr >= 1 ? `+₹${Number(rs.bid_step_cr).toFixed(0)} Cr` : `+₹${Math.round(rs.bid_step_cr * 100)}L`;
        stepEl.textContent = `Next step ${stepTxt}`;
      } else {
        stepEl.textContent = "";
      }
    }
    if ($("bidAmountLabel")) {
      $("bidAmountLabel").textContent = rs.phase === "hammer_sold" ? "Sold Price" : hasBid ? "Current Highest Bid" : "Opening Base Price";
    }
    if ($("currentBidPrice")) {
      $("currentBidPrice").textContent = hasBid
        ? fmtCr(rs.current_bid_cr)
        : p
        ? fmtCr(p.base_price_cr)
        : "₹0.00 Cr";
    }

    const leaderLogo = $("leadingTeamLogo");
    if ($("leadingTeamLabel")) {
      $("leadingTeamLabel").textContent = rs.phase === "hammer_sold" ? "Sold To" : "Leading Team";
    }
    if (hasBid && rs.highest_team_id) {
      const lt = rs.teams.find((t) => t.team_id === rs.highest_team_id);
      if (leaderLogo) {
        if (lt && lt.logo_url) {
          leaderLogo.src = lt.logo_url;
          leaderLogo.classList.remove("hidden");
        } else {
          leaderLogo.classList.add("hidden");
        }
      }
      if ($("leadingTeamName")) {
        $("leadingTeamName").textContent = rs.phase === "hammer_sold"
          ? `Sold to ${rs.highest_team_short}${rs.highest_is_bot ? " (AI)" : ""}`
          : `${rs.highest_team_short} — ${rs.highest_team_name}${rs.highest_is_bot ? " (AI)" : ""}`;
      }
    } else {
      if (leaderLogo) leaderLogo.classList.add("hidden");
      if ($("leadingTeamName")) $("leadingTeamName").textContent = "No bids yet";
    }

    // My wallet, Paddle button & Big Jump Bid buttons
    const myTeam = rs.teams.find((t) => t.user_id === state.user.id);
    const bidBtn = $("btnPlaceBid");
    const bidTxt = $("bidPaddleText") || bidBtn;
    const bidSub = $("bidPaddleSub");
    const bidHint = $("bidHint");
    let canBidNow = false;
    let mobLabel = "Raise Paddle";
    if (myTeam) {
      if ($("myWalletTeam")) $("myWalletTeam").textContent = `${myTeam.short_name} · ${myTeam.name}`;
      if ($("myWalletSquad")) $("myWalletSquad").textContent = `${myTeam.squad_count} / ${myTeam.max_players} players · Spent ${fmtCr(myTeam.spent_cr)}`;
      if ($("myWalletPurse")) $("myWalletPurse").textContent = fmtCr(myTeam.remaining_purse_cr);

      // Low purse siren check (only when purse <= 15 Cr and squad not yet full) — repeats every 2.5 minutes!
      const isLowPurse = Number(myTeam.remaining_purse_cr) <= LOW_PURSE_THRESHOLD_CR && myTeam.squad_count < myTeam.max_players;
      if ($("myWalletBox")) $("myWalletBox").style.borderColor = isLowPurse ? "rgba(239, 68, 68, 0.78)" : "";
      const lpKey = `${rs.room.room_code}:${myTeam.team_id}:${myTeam.squad_count}:${Number(myTeam.remaining_purse_cr).toFixed(2)}`;
      if (isLowPurse) {
        const nowMs = Date.now();
        if (state.lowPurseAlertedKey !== lpKey || (nowMs - (state.lowPurseLastRepeatTs || 0) >= LOW_PURSE_REPEAT_MS)) {
          state.lowPurseAlertedKey = lpKey;
          state.lowPurseLastRepeatTs = nowMs;
          triggerLowPurseAlert(myTeam);
        }
      } else {
        state.lowPurseAlertedKey = "";
        state.lowPurseLastRepeatTs = 0;
        if ($("lowPurseAlertBanner")) $("lowPurseAlertBanner").classList.add("hidden");
      }

      const nextBid = rs.next_bid_cr;
      const skippedIds = rs.skipped_team_ids || [];
      const mySkipped = skippedIds.includes(myTeam.team_id);
      const osFullForPlayer = Boolean(p && p.is_overseas && isOsFull(myTeam.overseas_count, myTeam.max_overseas));
      const skipBtn = $("btnSkipPlayer");
      const mobSkipBtn = $("btnMobileSkip");
      const canSkipNow = rs.phase === "bidding" && Boolean(p) && !mySkipped && rs.highest_team_id !== myTeam.team_id;
      if (skipBtn) {
        skipBtn.disabled = !canSkipNow;
        skipBtn.textContent = mySkipped ? "Passed" : "Pass";
      }
      if (mobSkipBtn) {
        mobSkipBtn.disabled = !canSkipNow;
        mobSkipBtn.textContent = mySkipped ? "Passed" : "Pass";
      }

      if (rs.phase !== "bidding" || !p || nextBid === null) {
        bidBtn.disabled = true;
        bidTxt.textContent = rs.phase === "paused" ? "Auction Paused" : rs.phase === "hammer_sold" ? `Sold to ${rs.highest_team_short}` : "Bidding Closed";
        if (bidSub) bidSub.textContent = rs.phase === "hammer_sold" ? fmtCr(rs.current_bid_cr) : "Wait for next player";
        mobLabel = bidTxt.textContent;
        bidHint.textContent = "";
      } else if (mySkipped) {
        bidBtn.disabled = true;
        bidTxt.textContent = "Passed";
        if (bidSub) bidSub.textContent = "Passed for your team";
        mobLabel = "Passed";
        bidHint.textContent = "You passed on this player — other teams can continue bidding";
      } else if (rs.highest_team_id === myTeam.team_id) {
        bidBtn.disabled = true;
        bidTxt.textContent = "Highest Bidder";
        if (bidSub) bidSub.textContent = `${myTeam.short_name} leads · ${fmtCr(rs.current_bid_cr)}`;
        mobLabel = "You Lead";
        bidHint.textContent = "Waiting for rival bids or the hammer";
      } else if (myTeam.squad_count >= myTeam.max_players) {
        bidBtn.disabled = true;
        bidTxt.textContent = "Squad Full";
        if (bidSub) bidSub.textContent = `${myTeam.max_players}/${myTeam.max_players} players`;
        mobLabel = "Squad Full";
        bidHint.textContent = "Maximum player limit reached";
      } else if (osFullForPlayer) {
        bidBtn.disabled = true;
        bidTxt.textContent = `OS Full (${myTeam.max_overseas}/${myTeam.max_overseas})`;
        if (bidSub) bidSub.textContent = `Max ${myTeam.max_overseas} overseas reached`;
        mobLabel = `OS Full (${myTeam.max_overseas}/${myTeam.max_overseas})`;
        bidHint.textContent = `Your team already has ${myTeam.max_overseas} overseas (OS) players`;
      } else if (myTeam.remaining_purse_cr < nextBid) {
        bidBtn.disabled = true;
        bidTxt.textContent = "Low Purse";
        if (bidSub) bidSub.textContent = `Need ${fmtCr(nextBid)}`;
        mobLabel = `Need ${fmtCr(nextBid)}`;
        bidHint.textContent = "Insufficient remaining purse for next bid";
      } else {
        bidBtn.disabled = false;
        canBidNow = true;
        bidTxt.textContent = "Raise Paddle";
        if (bidSub) bidSub.textContent = `Bid ${fmtCr(nextBid)}`;
        mobLabel = `Bid ${fmtCr(nextBid)}`;
        bidHint.textContent = hasBid ? `Raises bid for ${myTeam.short_name}` : `Opens bidding at base price for ${myTeam.short_name}`;
      }
    } else {
      if ($("myWalletTeam")) $("myWalletTeam").textContent = "Spectator Mode";
      if ($("myWalletSquad")) $("myWalletSquad").textContent = "-";
      if ($("myWalletPurse")) $("myWalletPurse").textContent = "-";
      bidBtn.disabled = true;
      bidTxt.textContent = "Spectating";
      if (bidSub) bidSub.textContent = "View only";
      if ($("btnSkipPlayer")) $("btnSkipPlayer").disabled = true;
      if ($("btnMobileSkip")) $("btnMobileSkip").disabled = true;
      mobLabel = "Spectating";
      bidHint.textContent = "";
    }

    // Enable/disable Big Jump Bid buttons (+50L, +1Cr, +2Cr, +5Cr)
    const baseRef = hasBid ? Number(rs.current_bid_cr) : (p ? Number(p.base_price_cr) : 0);
    document.querySelectorAll(".jump-bid-btn").forEach((jb) => {
      const jump = Number(jb.dataset.jump || 0);
      const targetAmt = Math.round((baseRef + jump) * 100) / 100;
      jb.disabled = !canBidNow || !myTeam || myTeam.remaining_purse_cr < targetAmt || targetAmt < (rs.next_bid_cr || 0);
      jb.title = canBidNow ? `Jump bid straight to ${fmtCr(targetAmt)}` : "";
    });

    // Sync Sticky Mobile Bid Bar (preserving SVG icon)
    const mobBar = $("mobileBidBar");
    const mobBtn = $("btnMobileBid");
    const mobTxt = $("mobBidText");
    const showMob = rs.room.status === "live" && state.activeTab === "stage";
    mobBar.classList.toggle("hidden", !showMob);
    mobBar.classList.toggle("active-bar", showMob);
    document.body.classList.toggle("has-mobile-bid-bar", showMob);
    $("mobCurBid").textContent = hasBid ? fmtCr(rs.current_bid_cr) : (p ? fmtCr(p.base_price_cr) : "₹0.00 Cr");
    $("mobPurseLeft").textContent = myTeam ? `${myTeam.short_name}: ${fmtCr(myTeam.remaining_purse_cr)} (${myTeam.squad_count}/${myTeam.max_players})` : "Spectator";
    mobBtn.disabled = bidBtn.disabled;
    if (mobTxt) mobTxt.textContent = mobLabel;
    else mobBtn.textContent = mobLabel;

    // Bid feed
    const feed = rs.recent_bids || [];
    $("bidFeed").innerHTML = feed.length
      ? feed
          .map(
            (b) => `
          <div class="bid-feed-item">
            <span>
              <strong style="color:var(--gold-bright);">${esc(b.short_name)}</strong>
              ${b.is_bot ? `<span class="badge badge-slate" style="font-size:9px;margin-left:4px;">AI</span>` : ""}
            </span>
            <strong>${fmtCr(b.amount_cr)}</strong>
          </div>`
          )
          .join("")
      : `<div style="font-size:12px;color:var(--text-muted);padding:8px 0;">Bids will appear here live.</div>`;

    // Host controls (now inside Menu drawer; guard if legacy elements absent)
    if ($("hostControls")) $("hostControls").classList.toggle("hidden", !isHost);
    if (isHost && $("btnHostPause")) {
      $("btnHostPause").textContent = rs.phase === "paused" ? "Resume" : "Pause";
    }
    if (isHost && $("btnMenuPause")) {
      $("btnMenuPause").textContent = rs.phase === "paused" ? "Resume Auction (Host)" : "Pause Auction (Host)";
    }
  }

  function renderSquadsTab(rs) {
    const sel = $("squadSelector");
    sel.innerHTML = rs.teams
      .map(
        (t) => `
        <button type="button" class="squad-tab ${state.selectedSquadTeamId === t.team_id ? "active" : ""}" data-team-id="${t.team_id}">
          <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
          <div style="min-width:0;">
            <div style="font-weight:700;font-size:14px;">${esc(t.short_name)} ${t.is_bot ? `<span style="color:var(--text-muted);font-size:10px;">AI</span>` : ""}</div>
            <div class="mono" style="font-size:11px;color:var(--gold-bright);">${fmtCr(t.remaining_purse_cr)}</div>
            <div style="font-size:10.5px;color:var(--text-muted);">${t.squad_count}/${t.max_players} · OS ${fmtOsRatio(t.overseas_count, t.max_overseas)}</div>
          </div>
        </button>`
      )
      .join("");

    sel.querySelectorAll(".squad-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedSquadTeamId = Number(btn.dataset.teamId);
        renderSquadsTab(state.roomState);
      });
    });

    const team = rs.teams.find((t) => t.team_id === state.selectedSquadTeamId);
    const panel = $("squadDetailPanel");
    if (!team) {
      panel.innerHTML = `<div class="empty-state">Select a franchise to view its squad.</div>`;
      return;
    }

    const cleanOwner = String(team.label || "").replace(/\s*\(AI\)\s*$/i, "");
    const header = `
      <div class="panel-head" style="flex-wrap:wrap;">
        <div style="display:flex;align-items:center;gap:14px;">
          <img src="${esc(team.logo_url)}" alt="${esc(team.short_name)}" style="width:52px;height:56px;object-fit:contain;">
          <div>
            <h2 class="panel-title">${esc(team.name)}</h2>
            <p class="panel-sub">${esc(cleanOwner)} · ${team.is_bot ? "AI Bot Managed" : "Human Manager"}</p>
          </div>
        </div>
        <div style="display:flex;gap:14px;flex-wrap:wrap;">
          <div class="dash-stat"><strong>${team.squad_count} / ${team.max_players}</strong><span>Squad Size</span></div>
          <div class="dash-stat"><strong>${fmtCr(team.spent_cr)}</strong><span>Spent</span></div>
          <div class="dash-stat"><strong>${fmtCr(team.remaining_purse_cr)}</strong><span>Purse Left</span></div>
        </div>
      </div>
      <div class="quota-pills">
        <span class="badge ${team.wk_count >= 1 ? "badge-emerald" : "badge-crimson"}">WK: ${team.wk_count || 0}/1 min</span>
        <span class="badge ${team.bowl_all_count >= 5 ? "badge-emerald" : "badge-crimson"}">BOWL+ALL: ${team.bowl_all_count || 0}/5 min</span>
        <span class="badge ${isOsFull(team.overseas_count, team.max_overseas) ? "badge-amber" : "badge-os"}">OS: ${fmtOsRatio(team.overseas_count, team.max_overseas)}${team.max_overseas !== null && team.max_overseas !== undefined ? " max" : " (No limit)"}</span>
        <span class="badge badge-slate">BAT: ${team.bat_count || 0}</span>
        <span class="badge badge-slate">ALL: ${team.all_count || 0}</span>
        <span class="badge badge-slate">FAST: ${team.fast_count || 0}</span>
        <span class="badge badge-slate">SPIN: ${team.spin_count || 0}</span>
      </div>`;

    const weaknesses = team.weaknesses || [];
    const weakHtml = team.squad.length
      ? weaknesses.length
        ? `<div class="weakness-box"><strong>Team Weakness Analyzer (${weaknesses.length})</strong><ul>${weaknesses.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>`
        : `<div class="weakness-box healthy"><strong>Team Weakness Analyzer:</strong> Balanced squad! Meets WK, BOWL+ALL, BAT, ALL &amp; OS targets.</div>`
      : "";

    if (!team.squad.length) {
      panel.innerHTML = `${header}<div class="empty-state">No players bought yet by ${esc(team.short_name)}.</div>`;
      return;
    }

    const isCompleted = rs.room.status === "completed";
    const renderRows = (items) =>
      items
        .map(
          (pl) => `
          <tr>
            <td>
              <div class="cell-player">
                <img src="${esc(pl.photo_url)}" alt="${esc(pl.name)}">
                <div>
                  <strong>${esc(pl.name)}</strong>
                  <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:2px;">
                    ${pl.is_overseas ? `<span class="badge badge-os" style="font-size:9px;padding:1px 5px;">OS</span>` : ""}
                    ${pl.is_retained ? `<span class="badge badge-gold" style="font-size:9px;padding:1px 5px;">RETAINED</span>` : ""}
                    ${pl.id === team.captain_player_id ? `<span class="badge badge-gold" style="font-size:9px;padding:1px 5px;">C</span>` : ""}
                    ${pl.id === team.vice_captain_player_id ? `<span class="badge badge-emerald" style="font-size:9px;padding:1px 5px;">VC</span>` : ""}
                  </div>
                </div>
              </div>
            </td>
            <td>${roleBadgeHtml(pl.role, pl.bowl_style)}</td>
            <td>${esc(pl.country)}</td>
            <td>${esc(SET_LABELS[pl.auction_set] || pl.auction_set)}</td>
            <td class="mono">${fmtCr(pl.base_price_cr)}</td>
            <td class="mono" style="color:var(--gold-bright);font-weight:700;">${fmtCr(pl.sold_price_cr)}</td>
          </tr>`
        )
        .join("");

    let body = "";
    if (isCompleted) {
      const sorted = [...team.squad].sort((a, b) => Number(b.sold_price_cr || 0) - Number(a.sold_price_cr || 0));
      body = `
        <div class="squad-role-section">
          <h3 class="squad-role-title">Full Squad — Sorted High Price → Low Price <span class="badge badge-gold">${sorted.length}</span></h3>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Player</th><th>Role</th><th>Country</th><th>Set</th><th>Base</th><th>Price</th></tr>
              </thead>
              <tbody>${renderRows(sorted)}</tbody>
            </table>
          </div>
        </div>`;
    } else {
      const groups = [
        { key: "BAT", title: "Batters", items: team.squad.filter((x) => x.role === "BAT") },
        { key: "WK", title: "Wicketkeepers", items: team.squad.filter((x) => x.role === "WK") },
        { key: "ALL", title: "All-Rounders", items: team.squad.filter((x) => x.role === "ALL") },
        { key: "FAST", title: "Fast Bowlers", items: team.squad.filter((x) => x.role === "BOWL" && x.bowl_style !== "SPIN") },
        { key: "SPIN", title: "Spin Bowlers", items: team.squad.filter((x) => x.role === "BOWL" && x.bowl_style === "SPIN") },
      ];
      body = groups
        .filter((g) => g.items.length > 0)
        .map(
          (g) => `
          <div class="squad-role-section">
            <h3 class="squad-role-title">${esc(g.title)} <span class="badge badge-slate">${g.items.length}</span></h3>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr><th>Player</th><th>Role</th><th>Country</th><th>Set</th><th>Base</th><th>Bought For</th></tr>
                </thead>
                <tbody>${renderRows(g.items)}</tbody>
              </table>
            </div>
          </div>`
        )
        .join("");
    }

    panel.innerHTML = header + weakHtml + body;
  }

  function updateTradePreview() {
    const box = $("tradePreviewBox");
    const submitBtn = $("btnSubmitTrade");
    const rs = state.roomState;
    if (!box || !rs) return;

    const tw = rs.trade_window || {};
    const until = Number(tw.until_ts || 0);
    const secs = until ? Math.max(0, until - Math.floor(Date.now() / 1000)) : 0;

    const fromId = Number($("tradeFromTeam")?.value || 0);
    const toId = Number($("tradeToTeam")?.value || 0);
    const giveId = $("tradeGivenPlayer")?.value ? Number($("tradeGivenPlayer").value) : null;
    const recvId = $("tradeReceivedPlayer")?.value ? Number($("tradeReceivedPlayer").value) : null;
    const cashAmt = Math.max(0, Number($("tradeCashCr")?.value || 0) || 0);
    const direction = $("tradeCashDirection")?.value || "to_to_from";
    const dealMode = $("tradeDealMode")?.value || "notebook";

    const tFrom = rs.teams.find((t) => t.team_id === fromId);
    const tTo = rs.teams.find((t) => t.team_id === toId);
    if (!tFrom || !tTo) {
      box.className = "trade-preview-box";
      box.innerHTML = `<div class="trade-preview-head">Trade Preview</div>Select both teams to preview purse changes.`;
      if (submitBtn) submitBtn.disabled = true;
      return;
    }

    if (fromId === toId) {
      box.className = "trade-preview-box is-error";
      box.innerHTML = `<div class="trade-preview-head">Trade Preview</div>Choose two different teams to trade.`;
      if (submitBtn) submitBtn.disabled = true;
      return;
    }

    const pGiven = giveId ? (tFrom.squad || []).find((pl) => pl.id === giveId) : null;
    const pRecv = recvId ? (tTo.squad || []).find((pl) => pl.id === recvId) : null;

    if (!pGiven && !pRecv) {
      box.className = "trade-preview-box";
      box.innerHTML = `<div class="trade-preview-head">Trade Preview</div>Select at least one player to calculate the exact Before → After purse for <strong>${esc(tFrom.short_name)}</strong> and <strong>${esc(tTo.short_name)}</strong>.`;
      if (submitBtn) submitBtn.disabled = true;
      return;
    }

    const givenPrice = pGiven ? Number(pGiven.sold_price_cr || 0) : 0;
    const recvPrice = pRecv ? Number(pRecv.sold_price_cr || 0) : 0;
    const signedCash = direction === "to_to_from" ? cashAmt : -cashAmt;
    const netToFrom = dealMode === "notebook"
      ? Math.round(((recvPrice - givenPrice) + signedCash) * 100) / 100
      : Math.round(signedCash * 100) / 100;

    const oldFrom = Math.round(Number(tFrom.remaining_purse_cr || 0) * 100) / 100;
    const oldTo = Math.round(Number(tTo.remaining_purse_cr || 0) * 100) / 100;
    const newFrom = Math.round((oldFrom + netToFrom) * 100) / 100;
    const newTo = Math.round((oldTo - netToFrom) * 100) / 100;

    const fmtSigned = (v) => `${v >= 0 ? "+" : "−"}₹${Math.abs(v).toFixed(2)} Cr`;
    const eqText = dealMode === "notebook"
      ? `(${recvPrice.toFixed(2)} − ${givenPrice.toFixed(2)}) ${signedCash >= 0 ? "+" : "−"} ${Math.abs(signedCash).toFixed(2)} = ${fmtSigned(netToFrom)} for ${tFrom.short_name}`
      : `Extra Cash Only: ${signedCash >= 0 ? `${tTo.short_name} → ${tFrom.short_name}` : `${tFrom.short_name} → ${tTo.short_name}`} ₹${cashAmt.toFixed(2)} Cr`;

    const hasPurseError = newFrom < 0 || newTo < 0;
    box.className = `trade-preview-box ${hasPurseError ? "is-error" : "is-ok"}`;

    const warnLine = hasPurseError
      ? `<div style="margin-top:6px;font-weight:700;">Insufficient purse: ${newFrom < 0 ? `${esc(tFrom.short_name)} short by ₹${Math.abs(newFrom).toFixed(2)} Cr` : `${esc(tTo.short_name)} short by ₹${Math.abs(newTo).toFixed(2)} Cr`}.</div>`
      : "";

    box.innerHTML = `
      <div class="trade-preview-head">${hasPurseError ? "Cannot Execute Trade" : "Live Purse Preview"}</div>
      <div style="color:#e2e8f0;">
        ${pGiven ? `<strong>${esc(tFrom.short_name)}</strong> sends ${esc(pGiven.name)} (₹${givenPrice.toFixed(2)} Cr) → <strong>${esc(tTo.short_name)}</strong>` : `<strong>${esc(tFrom.short_name)}</strong> sends <em>No player</em>`}
        <br>
        ${pRecv ? `<strong>${esc(tTo.short_name)}</strong> sends ${esc(pRecv.name)} (₹${recvPrice.toFixed(2)} Cr)` : `<strong>${esc(tTo.short_name)}</strong> sends <em>No player</em>`}
        ${cashAmt > 0 ? (direction === "to_to_from" ? ` + <strong>₹${cashAmt.toFixed(2)} Cr cash</strong> → ${esc(tFrom.short_name)}` : ` (gets <strong>₹${cashAmt.toFixed(2)} Cr cash</strong> from ${esc(tFrom.short_name)})`) : ""}
      </div>
      <div class="trade-preview-eq">${esc(eqText)}</div>
      <div class="trade-preview-grid">
        <div class="trade-preview-team">
          <div class="tp-name">${esc(tFrom.short_name)} Purse</div>
          <div class="tp-purse ${newFrom < 0 ? "neg" : ""}">₹${oldFrom.toFixed(2)} → ₹${newFrom.toFixed(2)} Cr</div>
          <div class="tp-delta ${netToFrom >= 0 ? "pos" : "neg"}">${fmtSigned(netToFrom)}</div>
        </div>
        <div class="trade-preview-team">
          <div class="tp-name">${esc(tTo.short_name)} Purse</div>
          <div class="tp-purse ${newTo < 0 ? "neg" : ""}">₹${oldTo.toFixed(2)} → ₹${newTo.toFixed(2)} Cr</div>
          <div class="tp-delta ${-netToFrom >= 0 ? "pos" : "neg"}">${fmtSigned(-netToFrom)}</div>
        </div>
      </div>
      ${warnLine}
    `;

    if (submitBtn) {
      submitBtn.disabled = secs <= 0 || hasPurseError;
    }
  }

  function renderTradesTab(rs, isHost) {
    const fromSel = $("tradeFromTeam");
    const toSel = $("tradeToTeam");
    const giveSel = $("tradeGivenPlayer");
    const recvSel = $("tradeReceivedPlayer");
    const logWrap = $("tradesLogWrap");
    if (!fromSel || !toSel || !giveSel || !recvSel || !logWrap) return;

    const prevGive = giveSel.value;
    const prevRecv = recvSel.value;

    const myTeam = rs.teams.find((t) => t.user_id === state.user.id);
    const eligibleFrom = isHost ? rs.teams : rs.teams.filter((t) => t.user_id === state.user.id);
    const fromList = eligibleFrom.length ? eligibleFrom : rs.teams;

    let prevFrom = Number(fromSel.value) || 0;
    if (!fromList.some((t) => t.team_id === prevFrom)) {
      prevFrom = myTeam && fromList.some((t) => t.team_id === myTeam.team_id)
        ? myTeam.team_id
        : (fromList[0] ? fromList[0].team_id : 0);
    }

    let prevTo = Number(toSel.value) || 0;
    if (!rs.teams.some((t) => t.team_id === prevTo)) {
      const other = rs.teams.find((t) => t.team_id !== prevFrom) || rs.teams[0];
      prevTo = other ? other.team_id : 0;
    }

    fromSel.innerHTML = fromList
      .map((t) => `<option value="${t.team_id}" ${t.team_id === prevFrom ? "selected" : ""}>${esc(t.short_name)} — ${fmtCr(t.remaining_purse_cr)} left</option>`)
      .join("");
    toSel.innerHTML = rs.teams
      .map((t) => `<option value="${t.team_id}" ${t.team_id === prevTo ? "selected" : ""}>${esc(t.short_name)} — ${fmtCr(t.remaining_purse_cr)} left</option>`)
      .join("");

    const populatePlayers = (sel, tid, desiredVal) => {
      const tm = rs.teams.find((x) => x.team_id === Number(tid));
      const sq = tm ? tm.squad : [];
      sel.innerHTML =
        `<option value="">-- None --</option>` +
        sq.map((pl) => `<option value="${pl.id}">${esc(pl.name)} (${pl.role}${pl.is_overseas ? " · OS" : ""}) — ${fmtCr(pl.sold_price_cr)}</option>`).join("");
      if (desiredVal && sq.some((pl) => String(pl.id) === String(desiredVal))) {
        sel.value = String(desiredVal);
      } else {
        sel.value = "";
      }
    };
    populatePlayers(giveSel, fromSel.value, prevGive);
    populatePlayers(recvSel, toSel.value, prevRecv);
    updateTradePreview();

    const trades = (rs.trade_window && rs.trade_window.trades) || [];
    if (!trades.length) {
      logWrap.innerHTML = `<div class="empty-state">No trades completed yet.</div>`;
      return;
    }
    logWrap.innerHTML = trades
      .map((tr) => `<div class="trade-log-item"><span>${esc(tr.summary)}</span><span class="badge badge-emerald">DONE</span></div>`)
      .join("");
  }

  function renderSoldTab(rs) {
    const teamSel = $("soldFilterTeam");
    const prev = teamSel.value;
    teamSel.innerHTML =
      `<option value="">All Teams</option>` +
      rs.teams.map((t) => `<option value="${t.team_id}">${esc(t.short_name)} — ${esc(t.name)}</option>`).join("");
    teamSel.value = prev;

    const fTeam = teamSel.value;
    const fSet = $("soldFilterSet").value;
    const fRole = $("soldFilterRole").value;

    const list = (rs.sold_players || []).filter((pl) => {
      if (fTeam && String(pl.sold_to_team_id) !== fTeam) return false;
      if (fSet && pl.auction_set !== fSet) return false;
      if (fRole) {
        if (fRole === "FAST" && !(pl.role === "BOWL" && pl.bowl_style !== "SPIN")) return false;
        else if (fRole === "SPIN" && !(pl.role === "BOWL" && pl.bowl_style === "SPIN")) return false;
        else if (["BAT", "WK", "ALL"].includes(fRole) && pl.role !== fRole) return false;
      }
      return true;
    });

    const wrap = $("soldTableWrap");
    if (!list.length) {
      wrap.innerHTML = `<div class="empty-state">No sold players match this filter yet.</div>`;
      return;
    }

    wrap.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Player</th><th>Role</th><th>Set</th><th>Sold To</th><th>Base Price</th><th>Sold Price</th></tr>
          </thead>
          <tbody>
            ${list
              .map(
                (pl) => `
              <tr>
                <td>
                  <div class="cell-player">
                    <img src="${esc(pl.photo_url)}" alt="${esc(pl.name)}">
                    <div>
                      <strong>${esc(pl.name)}</strong>
                      <div style="font-size:11px;color:var(--text-muted);">${esc(pl.country)}</div>
                    </div>
                  </div>
                </td>
                <td>${roleBadgeHtml(pl.role, pl.bowl_style)}</td>
                <td>${esc(SET_LABELS[pl.auction_set] || pl.auction_set)}</td>
                <td>
                  <div style="display:flex;align-items:center;gap:7px;">
                    <img src="${esc(pl.sold_team_logo || "")}" alt="" style="width:24px;height:26px;object-fit:contain;">
                    <strong>${esc(pl.sold_team_short)}</strong>
                  </div>
                </td>
                <td class="mono">${fmtCr(pl.base_price_cr)}</td>
                <td class="mono" style="color:var(--emerald-bright);font-weight:700;">${fmtCr(pl.sold_price_cr)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function renderUnsoldTab(rs, isHost) {
    const fSet = $("unsoldFilterSet").value;
    const list = (rs.unsold_players || []).filter((pl) => (!fSet ? true : pl.auction_set === fSet));

    $("btnStartAccelerated").classList.toggle("hidden", !(isHost && rs.unsold_players.length > 0 && (rs.phase === "completed" || rs.counts.pending === 0)));

    const wrap = $("unsoldTableWrap");
    if (!list.length) {
      wrap.innerHTML = `<div class="empty-state">No unsold players right now.</div>`;
      return;
    }

    wrap.innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Player</th><th>Role</th><th>Set</th><th>Country</th><th>Last Year Stats</th><th>Base Price</th></tr>
          </thead>
          <tbody>
            ${list
              .map((pl) => {
                const st = pl.stats || {};
                const statSummary = st.wickets ? `${st.runs || 0} R · ${st.wickets} W · Econ ${st.econ || "-"}` : `${st.runs || 0} R · SR ${st.sr || "-"}`;
                return `
                  <tr>
                    <td>
                      <div class="cell-player">
                        <img src="${esc(pl.photo_url)}" alt="${esc(pl.name)}">
                        <strong>${esc(pl.name)}</strong>
                      </div>
                    </td>
                    <td>${roleBadgeHtml(pl.role, pl.bowl_style)}</td>
                    <td>${esc(SET_LABELS[pl.auction_set] || pl.auction_set)}</td>
                    <td>${esc(pl.country)}</td>
                    <td style="font-size:12px;color:var(--text-secondary);">${esc(statSummary)}</td>
                    <td class="mono">${fmtCr(pl.base_price_cr)}</td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function renderQueueTab(rs) {
    const list = (rs.upcoming_players && rs.upcoming_players.length)
      ? rs.upcoming_players
      : (rs.pending_preview || []);
    const wrap = $("queueWrap");
    if (!wrap) return;

    const rulesStripHtml = `
      <div class="bid-rules-strip" aria-label="Bid increment rules">
        <span class="bid-rules-label">Bid Increments:</span>
        <span>₹30L–₹1 Cr: <strong>+5L</strong></span>
        <span style="opacity:0.4;">•</span>
        <span>₹1–₹5 Cr: <strong>+20L</strong></span>
        <span style="opacity:0.4;">•</span>
        <span>₹5 Cr+: <strong>+25L</strong></span>
      </div>`;

    if (!list.length) {
      wrap.innerHTML = `${rulesStripHtml}<div class="empty-state">No more players pending in the queue.</div>`;
      return;
    }

    const setDefs = [
      { key: "marquee", title: "Marquee Set", badge: "badge-gold" },
      { key: "bat", title: "Batsman Set", badge: "badge-emerald" },
      { key: "all", title: "All-Rounder Set", badge: "badge-amber" },
      { key: "bowl", title: "Bowling Set", badge: "badge-crimson" },
      { key: "wk", title: "Wicketkeeper Set", badge: "badge-os" },
    ];
    const buckets = { marquee: [], bat: [], all: [], bowl: [], wk: [] };

    list.forEach((pl) => {
      const wave = String(pl.set_wave_label || "");
      if (wave.toLowerCase().startsWith("marquee") || Number(pl.base_price_cr || 0) >= 5.0) {
        buckets.marquee.push(pl);
      } else if (pl.role === "BAT") {
        buckets.bat.push(pl);
      } else if (pl.role === "ALL") {
        buckets.all.push(pl);
      } else if (pl.role === "BOWL") {
        buckets.bowl.push(pl);
      } else if (pl.role === "WK") {
        buckets.wk.push(pl);
      } else {
        buckets.bat.push(pl);
      }
    });

    const activeKey = state.selectedQueueSet || "all_sets";
    const pillsHtml = `
      <div class="upcoming-sets-pills" role="tablist" aria-label="Filter upcoming sets">
        <button type="button" class="upcoming-set-pill ${activeKey === "all_sets" ? "active" : ""}" data-qset="all_sets">
          All Sets <span class="usp-cnt">${list.length}</span>
        </button>
        ${setDefs
          .map(
            (sd) => `
          <button type="button" class="upcoming-set-pill ${activeKey === sd.key ? "active" : ""}" data-qset="${sd.key}">
            ${esc(sd.title)} <span class="usp-cnt">${buckets[sd.key].length}</span>
          </button>`
          )
          .join("")}
      </div>`;

    const visibleSets = setDefs.filter((sd) =>
      activeKey === "all_sets" ? buckets[sd.key].length > 0 : sd.key === activeKey
    );

    const cardsHtml = visibleSets
      .map((sd) => {
        const items = buckets[sd.key];
        if (!items.length) {
          return `
            <section class="upcoming-set-card">
              <div class="upcoming-set-head">
                <div class="upcoming-set-title-wrap">
                  <span class="badge ${sd.badge}">${esc(sd.title)}</span>
                  <span class="upcoming-set-sub">0 left</span>
                </div>
              </div>
              <div class="empty-state" style="border:none;border-radius:0;">All players from this set have already come up.</div>
            </section>`;
        }
        const prices = items.map((x) => Number(x.base_price_cr || 0)).filter((n) => n > 0);
        const minP = prices.length ? Math.min(...prices) : 0;
        const maxP = prices.length ? Math.max(...prices) : 0;
        const rangeTxt = minP === maxP ? `Base ${fmtCr(minP)}` : `Base ${fmtCr(minP)}–${fmtCr(maxP)}`;
        return `
          <section class="upcoming-set-card">
            <div class="upcoming-set-head">
              <div class="upcoming-set-title-wrap">
                <span class="upcoming-set-title">${esc(sd.title)}</span>
                <span class="badge ${sd.badge}">${items.length} Left</span>
              </div>
              <span class="upcoming-set-sub">${esc(rangeTxt)}</span>
            </div>
            <div class="q-player-grid">
              ${items
                .map((pl, idx) => {
                  const st = pl.stats || {};
                  const summary = st.wickets ? `${st.wickets} W (${st.econ || "-"} econ)` : `${st.runs || 0} R (${st.sr || "-"} SR)`;
                  return `
                    <article class="q-player-card">
                      <img src="${esc(pl.photo_url)}" alt="${esc(pl.name)}" loading="lazy">
                      <div class="q-player-main">
                        <div class="q-player-name">
                          <span style="color:var(--text-muted);font-size:11px;font-family:var(--font-mono);">#${idx + 1}</span>
                          <span>${esc(pl.name)}</span>
                          ${pl.is_overseas ? `<span class="badge badge-os" style="font-size:8.5px;padding:1px 4px;">OS</span>` : ""}
                        </div>
                        <div class="q-player-tags">
                          ${roleBadgeHtml(pl.role, pl.bowl_style)}
                          ${pl.bat_potential != null ? `<span class="pot-pill pot-bat pot-mini">BAT ${Number(pl.bat_potential)}</span>` : ""}
                          ${pl.bowl_potential != null ? `<span class="pot-pill pot-bowl pot-mini">BOWL ${Number(pl.bowl_potential)}</span>` : ""}
                          <span class="badge badge-slate" style="font-size:9px;padding:1px 5px;">${esc(pl.set_wave_label || SET_LABELS[pl.auction_set] || pl.auction_set)}</span>
                        </div>
                        <div class="q-player-meta">${esc(pl.country)} • ${esc(summary)}</div>
                      </div>
                      <div class="q-player-price">
                        <strong>${fmtCr(pl.base_price_cr)}</strong>
                        <span>Base</span>
                      </div>
                    </article>`;
                })
                .join("")}
            </div>
          </section>`;
      })
      .join("");

    wrap.innerHTML = `${rulesStripHtml}${pillsHtml}<div class="upcoming-sets-list">${cardsHtml}</div>`;
    wrap.querySelectorAll("[data-qset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedQueueSet = btn.dataset.qset;
        renderQueueTab(state.roomState);
      });
    });
  }

  function renderJudgesTab(rs, isHost) {
    const jData = rs.judging;
    if (!jData) return;

    const judges = jData.judges || [];
    const maxTotal = jData.max_total || 200;
    $("judgeRulesSubtitle").textContent = `Captain: 30 pts · Vice-Captain: 20 pts · Each other player: 10 pts · ${rs.room.auction_type.toUpperCase()} Total: ${maxTotal} pts`;
    $("btnAutoScoreJudges").classList.toggle("hidden", !isHost);

    // Winner banner (responsive & overflow-safe + firecracker blast!)
    const wb = $("judgeWinnerBanner");
    if (jData.winner) {
      const w = jData.winner;
      const cleanWLabel = String(w.label || "").replace(/\s*\(AI\)\s*$/i, "");
      wb.classList.remove("hidden");
      wb.innerHTML = `
        <div class="winner-banner-left">
          <img src="${esc(w.logo_url)}" alt="${esc(w.short_name)}">
          <div>
            <div style="font-size:11px;letter-spacing:0.14em;text-transform:uppercase;color:var(--gold-bright);font-weight:700;">Auction Champion</div>
            <div class="winner-title">${esc(w.name)} (${esc(w.short_name)})</div>
            <div style="font-size:12.5px;color:var(--text-secondary);">${esc(cleanWLabel)}${w.is_bot ? " · AI" : ""} · ${w.squad_count} players scored by ${judges.length || 5} Legend Judges</div>
            <button type="button" class="btn-replay-blast" id="btnReplayFireworks">Replay Firecrackers</button>
          </div>
        </div>
        <div class="winner-score-block">
          <div class="winner-score">${esc(w.final_score_display)} / ${maxTotal}</div>
          <div style="font-size:11px;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.08em;">Average of ${judges.length || 5} Judges</div>
        </div>`;
      if ($("btnReplayFireworks")) {
        $("btnReplayFireworks").addEventListener("click", launchFireworks);
      }
      if ((rs.room.status === "completed" || rs.phase === "completed") && state.fireworksPlayedForRoom !== rs.room.room_code) {
        state.fireworksPlayedForRoom = rs.room.room_code;
        launchFireworks();
        if (typeof speakAuctioneer === "function") {
          const msgEn = `Congratulations to ${w.name}! Winner of the auction with ${w.final_score_display} points out of ${maxTotal}!`;
          const msgHi = `Badhai ho ${w.name}! Judges ke final scores mein ${w.final_score_display} points ke saath champion!`;
          setTimeout(() => speakAuctioneer(msgEn, msgHi), 600);
        }
      }
    } else {
      wb.classList.add("hidden");
    }

    // 5 Legend Judges strip (names are strictly locked & read-only)
    $("judgesStrip").innerHTML = judges
      .map(
        (j) => `
        <div class="judge-card">
          <strong>${esc(j.judge_name)} <span class="judge-locked-pill">Locked</span></strong>
          <span>${esc(j.judge_focus || "Independent scoring panelist")}</span>
        </div>`
      )
      .join("");

    // Leaderboard (Screenshot 2 fix: clean owner label without duplicate "(AI) · AI" + responsive horizontal scroll!)
    const lb = jData.leaderboard || [];
    const jHeaders = judges
      .map((j) => `<th>${esc(String(j.judge_name || `J${j.judge_index}`).split(" ")[0])}</th>`)
      .join("");
    $("judgeLeaderboardWrap").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Rank</th>
              <th>Franchise</th>
              <th>Squad</th>
              ${jHeaders}
              <th>Total / ${maxTotal}</th>
            </tr>
          </thead>
          <tbody>
            ${lb
              .map((row) => {
                const rawLbl = String(row.label || "");
                const cleanLbl = rawLbl.replace(/\s*\(AI\)\s*$/i, "");
                const ownerLine = row.is_bot ? `${cleanLbl} · AI` : cleanLbl;
                const jCells = judges
                  .map((j) => `<td class="mono">${row.judge_totals[String(j.judge_index)] || 0}</td>`)
                  .join("");
                return `
              <tr>
                <td class="mono" style="font-weight:700;color:${row.rank === 1 ? "var(--gold-bright)" : "var(--text-muted)"};">#${row.rank}</td>
                <td>
                  <div class="cell-player">
                    <img src="${esc(row.logo_url)}" alt="" style="object-fit:contain;">
                    <div>
                      <strong>${esc(row.short_name)}</strong>
                      <div class="lb-owner-sub" title="${esc(ownerLine)}">${esc(ownerLine)}</div>
                    </div>
                  </div>
                </td>
                <td class="mono">${row.squad_count}</td>
                ${jCells}
                <td class="mono" style="font-size:15px;font-weight:700;color:${row.rank === 1 && jData.has_scores ? "var(--emerald-bright)" : "var(--gold-bright)"};">${row.final_score_display} / ${maxTotal}</td>
              </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;

    // Biggest Buys Leaderboard
    const bbWrap = $("biggestBuysWrap");
    if (bbWrap) {
      const buys = rs.biggest_buys || [];
      bbWrap.innerHTML = buys.length
        ? `<div class="table-wrap"><table>
            <thead><tr><th>#</th><th>Player</th><th>Role</th><th>Team</th><th>Price</th></tr></thead>
            <tbody>${buys.map((pl, idx) => `
              <tr>
                <td class="mono" style="font-weight:700;color:${idx < 3 ? "var(--gold-bright)" : "var(--text-muted)"};">#${idx + 1}</td>
                <td>
                  <div class="cell-player">
                    <img src="${esc(pl.photo_url)}" alt="">
                    <div><strong>${esc(pl.name)}</strong> ${pl.is_overseas ? `<span class="badge badge-os" style="font-size:9px;padding:1px 5px;">OS</span>` : ""}</div>
                  </div>
                </td>
                <td>${roleBadgeHtml(pl.role, pl.bowl_style)}</td>
                <td><strong>${esc(pl.sold_team_short || "-")}</strong></td>
                <td class="mono" style="color:var(--emerald-bright);font-weight:700;">${fmtCr(pl.sold_price_cr)}</td>
              </tr>`).join("")}
            </tbody></table></div>`
        : `<div class="empty-state">No auction buys recorded yet.</div>`;
    }

    // Playing XI + 1 Impact Player x All Teams
    const xiWrap = $("allTeamsLikelyXiWrap");
    if (xiWrap) {
      xiWrap.innerHTML = rs.teams
        .map((t) => {
          const xi = t.likely_xi || [];
          const imp = t.impact_player || null;
          const xiOsTxt = fmtOsRatio(t.xi_overseas_count, t.xi_max_overseas);
          const impHtml = imp
            ? `
              <div class="likely-xi-impact">
                <div>
                  <span class="likely-xi-impact-lbl">+1 Impact Player</span>
                  <strong>${esc(imp.name)}</strong> ${imp.is_overseas ? `<span class="badge badge-os" style="font-size:8.5px;padding:0 4px;">OS</span>` : ""}
                </div>
                <span class="badge badge-gold" style="font-size:9.5px;padding:2px 6px;">IMP · ${esc(imp.role)}</span>
              </div>`
            : "";
          return `
            <div class="likely-xi-card">
              <div class="likely-xi-head">
                <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
                <div style="min-width:0;">
                  <div style="font-weight:700;font-size:14px;">${esc(t.short_name)} — Playing XI${imp ? " + 1 IMP" : ""}</div>
                  <div style="font-size:11px;color:var(--text-muted);">WK ${t.wk_count || 0} · B+A ${t.bowl_all_count || 0} · XI OS ${xiOsTxt}</div>
                </div>
              </div>
              ${
                xi.length
                  ? `<ul class="likely-xi-list">${xi
                      .map((pl, idx) => {
                        const tag = pl.id === t.captain_player_id ? " (C)" : pl.id === t.vice_captain_player_id ? " (VC)" : "";
                        return `<li><span>${idx + 1}. ${esc(pl.name)}${tag} ${pl.is_overseas ? `<span class="badge badge-os" style="font-size:8.5px;padding:0 4px;">OS</span>` : ""}</span><span class="mono" style="font-size:10.5px;color:var(--gold-bright);">${esc(pl.role)}</span></li>`;
                      })
                      .join("")}</ul>${impHtml}`
                  : `<div style="font-size:12px;color:var(--text-muted);">No players bought yet.</div>`
              }
            </div>`;
        })
        .join("");
    }

    // Team selector for player-wise scorecard
    const sel = $("judgeTeamSelect");
    sel.innerHTML = rs.teams
      .map((t) => `<option value="${t.team_id}" ${state.selectedJudgeTeamId === t.team_id ? "selected" : ""}>${esc(t.short_name)} — ${esc(t.name)}</option>`)
      .join("");

    const team = rs.teams.find((t) => t.team_id === state.selectedJudgeTeamId);
    const lbRow = lb.find((x) => x.team_id === state.selectedJudgeTeamId);
    if (!team || !team.squad.length) {
      $("judgeLeadershipBar").innerHTML = `<span style="color:var(--text-muted);font-size:12.5px;">This team has not bought any players yet.</span>`;
      $("judgePlayerScoreTableWrap").innerHTML = `<div class="empty-state">Once players are bought, assign Captain (30), Vice-Captain (20), and score each player here.</div>`;
      return;
    }

    const canEditLeadership = isHost || team.user_id === state.user.id;
    const capOpts = [`<option value="">Select Captain (30 pts)</option>`]
      .concat(team.squad.map((p) => `<option value="${p.id}" ${team.captain_player_id === p.id ? "selected" : ""}>${esc(p.name)} (${esc(p.role)})</option>`))
      .join("");
    const vcOpts = [`<option value="">Select Vice-Captain (20 pts)</option>`]
      .concat(team.squad.map((p) => `<option value="${p.id}" ${team.vice_captain_player_id === p.id ? "selected" : ""}>${esc(p.name)} (${esc(p.role)})</option>`))
      .join("");

    $("judgeLeadershipBar").innerHTML = `
      <div class="field" style="min-width:220px;flex:1;">
        <label>Captain (out of 30 pts)</label>
        <select id="leadCapSelect" class="select" ${canEditLeadership ? "" : "disabled"}>${capOpts}</select>
      </div>
      <div class="field" style="min-width:220px;flex:1;">
        <label>Vice-Captain (out of 20 pts)</label>
        <select id="leadVcSelect" class="select" ${canEditLeadership ? "" : "disabled"}>${vcOpts}</select>
      </div>
      ${canEditLeadership ? `<button type="button" class="btn btn-primary" id="btnSaveLeadership">Save C / VC</button>` : ""}
    `;

    const saveBtn = $("btnSaveLeadership");
    if (saveBtn) {
      saveBtn.addEventListener("click", async () => {
        try {
          await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/leadership`, {
            method: "POST",
            body: JSON.stringify({
              team_id: team.team_id,
              captain_player_id: $("leadCapSelect").value ? Number($("leadCapSelect").value) : null,
              vice_captain_player_id: $("leadVcSelect").value ? Number($("leadVcSelect").value) : null,
            }),
          });
          toast("Captain & Vice-Captain updated!", "sold");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    const pScores = (lbRow && lbRow.player_scores) || {};
    const jScoreHeads = judges.map((j) => `<th>${esc(String(j.judge_name || `J${j.judge_index}`).split(" ")[0])}</th>`).join("");
    $("judgePlayerScoreTableWrap").innerHTML = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Player</th>
              <th>Tag</th>
              <th>Max</th>
              ${jScoreHeads}
              <th>Avg</th>
            </tr>
          </thead>
          <tbody>
            ${team.squad
              .map((pl) => {
                const sc = pScores[String(pl.id)] || { role_tag: "P", max_points: 10, judges: {}, avg_points: 0 };
                const badgeCls = sc.role_tag === "C" ? "badge-gold" : sc.role_tag === "VC" ? "badge-emerald" : "badge-slate";
                const tagLabel = sc.role_tag === "C" ? "CAPTAIN" : sc.role_tag === "VC" ? "V-CAPTAIN" : "PLAYER";
                const cells = judges
                  .map((j) => {
                    const jIdx = j.judge_index;
                    const val = (sc.judges && sc.judges[String(jIdx)]) || 0;
                    return isHost
                      ? `<td><input type="number" step="0.5" min="0" max="${sc.max_points}" class="input score-input" data-sc-j="${jIdx}" data-sc-p="${pl.id}" value="${val}"></td>`
                      : `<td class="mono">${val}</td>`;
                  })
                  .join("");
                return `
                  <tr>
                    <td>
                      <div class="cell-player">
                        <img src="${esc(pl.photo_url)}" alt="">
                        <div><strong>${esc(pl.name)}</strong><div style="font-size:11px;color:var(--text-muted);">${esc(pl.role)} · ${fmtCr(pl.sold_price_cr)}</div></div>
                      </div>
                    </td>
                    <td><span class="badge ${badgeCls}">${tagLabel}</span></td>
                    <td class="mono">${sc.max_points}</td>
                    ${cells}
                    <td class="mono" style="color:var(--gold-bright);font-weight:700;">${sc.avg_points}</td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;

    if (isHost) {
      $("judgePlayerScoreTableWrap").querySelectorAll("[data-sc-j]").forEach((inp) => {
        inp.addEventListener("change", async () => {
          try {
            await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/judges/score`, {
              method: "POST",
              body: JSON.stringify({
                judge_index: Number(inp.dataset.scJ),
                team_id: team.team_id,
                player_id: Number(inp.dataset.scP),
                points: Number(inp.value) || 0,
              }),
            });
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    }
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    $("tabStage").classList.toggle("hidden", tabName !== "stage");
    $("tabSquads").classList.toggle("hidden", tabName !== "squads");
    if ($("tabTrades")) $("tabTrades").classList.toggle("hidden", tabName !== "trades");
    $("tabJudges").classList.toggle("hidden", tabName !== "judges");
    $("tabSold").classList.toggle("hidden", tabName !== "sold");
    $("tabUnsold").classList.toggle("hidden", tabName !== "unsold");
    $("tabQueue").classList.toggle("hidden", tabName !== "queue");
    if ($("teamsRibbon")) $("teamsRibbon").classList.add("hidden");
    const showMob = Boolean(state.roomState && state.roomState.room.status === "live" && tabName === "stage");
    $("mobileBidBar").classList.toggle("hidden", !showMob);
    $("mobileBidBar").classList.toggle("active-bar", showMob);
    document.body.classList.toggle("has-mobile-bid-bar", showMob);
    if (state.roomState && state.roomState.room && state.roomState.room.status !== "lobby") {
      renderActiveTab(state.roomState);
    }
  }

  function copyRoomCode() {
    if (!state.roomCode) return;
    const done = () => toast(`Copied Room ID: ${state.roomCode}`, "info");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(state.roomCode).then(done, () => {
        fallbackCopy(state.roomCode, done);
      });
    } else {
      fallbackCopy(state.roomCode, done);
    }
  }

  function fallbackCopy(text, onOk) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      onOk();
    } catch {
      toast(`Room ID: ${text}`, "info");
    }
  }

  function speakVoiceTest() {
    unlockAudioAndVoice();
    if (!("speechSynthesis" in window)) {
      toast("Speech voice is not supported by this browser", "error");
      return;
    }
    if (state.voiceLang === "off") {
      state.voiceLang = "both";
      if ($("voiceLangSelect")) $("voiceLangSelect").value = "both";
      if ($("menuVoiceSelect")) $("menuVoiceSelect").value = "both";
    }
    if (state.voiceLang === "both") {
      speakAuctioneer(
        "English and Hindi live auctioneer voice is active! Next bid ready!",
        "इंग्लिश और हिन्दी लाइव ऑक्शनियर वॉइस चालू है! अगली बोली के लिए तैयार!",
        true,
        "English aur Hindi live auctioneer voice chalu hai! Agli boli ke liye taiyaar!"
      );
      toast("Testing EN + HI bilingual auctioneer voice...", "info");
    } else if (state.voiceLang === "hi") {
      const hasNativeHi = Boolean(findHindiVoice());
      speakAuctioneer(
        "Hindi auctioneer voice is active!",
        "शुभ संध्या, देवियों और सज्जनों! मॉक आईपीएल ऑक्शन विद फ्रेंड्स में आपका स्वागत है! आइए आज का ऑक्शन शुरू करते हैं!",
        true,
        "Good evening, ladies and gentlemen! Mock IPL Auction with Friends mein aapka swagat hai! Aaiye aaj ka auction shuru karte hain!"
      );
      toast(
        hasNativeHi
          ? "Testing Hindi auctioneer voice..."
          : "Hindi voice active (Hinglish fallback — no Hindi voice installed on this device)",
        "info"
      );
    } else {
      speakAuctioneer(
        "Good evening, ladies and gentlemen! Welcome to Mock IPL Auction with Friends! Let's begin today's auction!",
        null,
        true
      );
      toast("Testing English auctioneer voice...", "info");
    }
  }

  function openMenuDrawer(open) {
    const d = $("appMenuDrawer");
    const b = $("menuBackdrop");
    const btn = $("btnMenuToggle");
    if (!d || !b) return;
    d.classList.toggle("hidden", !open);
    b.classList.toggle("hidden", !open);
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) syncMenuVisibility($("viewRoom").classList.contains("hidden") ? ($("viewDashboard").classList.contains("hidden") ? "login" : "dashboard") : "room");
  }

  function shareInviteLink() {
    if (!state.roomCode) return;
    const url = `${window.location.origin}/?room=${encodeURIComponent(state.roomCode)}`;
    const text = `Join my Mock IPL Auction with Friends room (${state.roomCode}): ${url}`;
    if (navigator.share) {
      navigator.share({ title: "Mock IPL Auction with Friends", text, url }).catch(() => {});
      return;
    }
    const done = () => toast(`Invite link copied! Share Room ID: ${state.roomCode}`, "sold");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(done, () => fallbackCopy(url, done));
    } else {
      fallbackCopy(url, done);
    }
  }

  function openAllPursesModal() {
    const m = $("allPursesModal");
    const body = $("allPursesBody");
    const rs = state.roomState;
    if (!m || !body || !rs) return;
    body.innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>Team</th><th>Purse Left</th><th>Spent</th><th>Squad</th><th>WK</th><th>B+A</th><th>OS</th></tr></thead>
      <tbody>${rs.teams.map((t) => `
        <tr>
          <td><div class="cell-player"><img src="${esc(t.logo_url)}" alt="" style="width:26px;height:28px;object-fit:contain;"><strong>${esc(t.short_name)}</strong></div></td>
          <td class="mono" style="color:var(--emerald-bright);font-weight:700;">${fmtCr(t.remaining_purse_cr)}</td>
          <td class="mono">${fmtCr(t.spent_cr)}</td>
          <td class="mono">${t.squad_count}/${t.max_players}</td>
          <td class="mono" style="color:${t.wk_count >= 1 ? "var(--emerald-bright)" : "#fca5a5"};">${t.wk_count || 0}/1</td>
          <td class="mono" style="color:${t.bowl_all_count >= 5 ? "var(--emerald-bright)" : "#fca5a5"};">${t.bowl_all_count || 0}/5</td>
          <td class="mono" style="color:${isOsFull(t.overseas_count, t.max_overseas) ? "#fbbf24" : "var(--text-primary)"};">${fmtOsRatio(t.overseas_count, t.max_overseas)}</td>
        </tr>`).join("")}
      </tbody></table></div>`;
    m.classList.remove("hidden");
  }

  function openAllTeamsInfoModal(filterTeamId = null) {
    const modal = $("allTeamsInfoModal");
    const strip = $("allTeamsFilterStrip");
    const body = $("allTeamsInfoBody");
    const rs = state.roomState;
    if (!modal || !strip || !body || !rs) return;

    const activeFilter = filterTeamId ? Number(filterTeamId) : 0;
    strip.innerHTML =
      `<button type="button" class="at-chip ${activeFilter === 0 ? "active" : ""}" data-at-filter="0">All Teams (${rs.teams.length})</button>` +
      rs.teams
        .map(
          (t) => `<button type="button" class="at-chip ${activeFilter === t.team_id ? "active" : ""}" data-at-filter="${t.team_id}">${esc(t.short_name)} (${t.squad_count})</button>`
        )
        .join("");

    strip.querySelectorAll("[data-at-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const fid = Number(btn.dataset.atFilter);
        openAllTeamsInfoModal(fid || null);
      });
    });

    const teamsToShow = activeFilter ? rs.teams.filter((t) => t.team_id === activeFilter) : rs.teams;
    body.innerHTML = teamsToShow
      .map((t) => {
        const isMine = state.user && t.user_id === state.user.id;
        const cleanOwner = String(t.label || "").replace(/\s*\(AI\)\s*$/i, "");
        const sq = [...(t.squad || [])].sort((a, b) => Number(b.sold_price_cr || 0) - Number(a.sold_price_cr || 0));
        const tableHtml = sq.length
          ? `<table class="at-player-table">
              <thead><tr><th>Player</th><th>Role</th><th>Country</th><th class="price">Price</th></tr></thead>
              <tbody>${sq
                .map((pl) => {
                  const flags = [
                    pl.is_overseas ? `<span class="badge badge-os" style="font-size:8.5px;padding:1px 4px;">OS</span>` : "",
                    pl.is_retained ? `<span class="badge badge-gold" style="font-size:8.5px;padding:1px 4px;">R</span>` : "",
                    pl.id === t.captain_player_id ? `<span class="badge badge-gold" style="font-size:8.5px;padding:1px 4px;">C</span>` : "",
                    pl.id === t.vice_captain_player_id ? `<span class="badge badge-emerald" style="font-size:8.5px;padding:1px 4px;">VC</span>` : "",
                  ].filter(Boolean).join(" ");
                  return `
                    <tr>
                      <td><strong>${esc(pl.name)}</strong> ${flags}</td>
                      <td>${roleBadgeHtml(pl.role, pl.bowl_style)}</td>
                      <td style="font-size:11px;color:var(--text-muted);">${esc(pl.country)}</td>
                      <td class="price">${fmtCr(pl.sold_price_cr)}</td>
                    </tr>`;
                })
                .join("")}
              </tbody>
            </table>`
          : `<div class="lt-empty" style="font-size:12px;padding:6px 0;">No players acquired yet.</div>`;

        const isRoomHost = Number(t.user_id) === Number(rs.room.host_user_id);
        const isHostViewer = state.user && Number(rs.room.host_user_id) === Number(state.user.id);
        const canRemove = isHostViewer && !t.is_bot && !isRoomHost;
        return `
          <div class="at-team-block ${isMine ? "mine" : ""}">
            <div class="at-team-header">
              <div class="at-team-id">
                <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
                <div>
                  <strong>${esc(t.name)} (${esc(t.short_name)})</strong>
                  <span>${esc(cleanOwner)} · ${isMine ? "YOU" : t.is_bot ? "AI Bot" : "Player"}${isRoomHost ? " · HOST" : ""}</span>
                </div>
              </div>
              <div class="at-team-stats">
                <span style="color:var(--emerald-bright);font-weight:700;">Left: ${fmtCr(t.remaining_purse_cr)}</span>
                <span style="color:var(--text-secondary);">Spent: ${fmtCr(t.spent_cr)}</span>
                <span style="color:var(--gold-bright);">Squad: ${t.squad_count}/${t.max_players}</span>
                ${canRemove ? `<button type="button" class="btn-remove-player" data-at-remove-team="${t.team_id}" data-at-remove-name="${esc(cleanOwner)}">Remove</button>` : ""}
              </div>
            </div>
            <div class="at-role-pills">
              <span class="badge ${t.wk_count >= 1 ? "badge-emerald" : "badge-crimson"}">WK: ${t.wk_count || 0}/1</span>
              <span class="badge ${t.bowl_all_count >= 5 ? "badge-emerald" : "badge-crimson"}">B+A: ${t.bowl_all_count || 0}/5</span>
              <span class="badge ${isOsFull(t.overseas_count, t.max_overseas) ? "badge-amber" : "badge-os"}">OS: ${fmtOsRatio(t.overseas_count, t.max_overseas)}</span>
              <span class="badge badge-slate">BAT: ${t.bat_count || 0}</span>
              <span class="badge badge-slate">ALL: ${t.all_count || 0}</span>
              <span class="badge badge-slate">FAST: ${t.fast_count || 0}</span>
              <span class="badge badge-slate">SPIN: ${t.spin_count || 0}</span>
            </div>
            ${tableHtml}
          </div>`;
      })
      .join("");

    body.querySelectorAll("[data-at-remove-team]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await removeParticipantByHost(btn.dataset.atRemoveTeam, btn.dataset.atRemoveName || "this player");
        if (state.roomState) openAllTeamsInfoModal(activeFilter || null);
      });
    });

    modal.classList.remove("hidden");
  }

  async function previewAndOpenJoinModal(room_code, password = "") {
    try {
      const preview = await api("/api/rooms/join/preview", {
        method: "POST",
        body: JSON.stringify({ room_code, password }),
      });
      if (preview.already_joined_team_id) {
        await enterRoom(preview.room_code);
        return;
      }
      if (preview.status !== "lobby") {
        toast("Auction has already started in this room", "error");
        return;
      }
      if (preview.is_full || !preview.open_teams.length) {
        toast("All franchise slots are full in this room", "error");
        return;
      }
      state.joinPreview = { ...preview, password };
      state.selectedJoinTeamId = preview.open_teams[0].id;
      if ($("joinOwnerName") && state.user && !$("joinOwnerName").value) {
        $("joinOwnerName").value = state.user.display_name;
      }
      if ($("joinRoomMeta")) {
        $("joinRoomMeta").textContent = `${preview.name} (${preview.auction_type.toUpperCase()} · ${preview.team_count} teams)`;
      }
      renderJoinTeamPicker();
      if ($("joinTeamModal")) $("joinTeamModal").classList.remove("hidden");
    } catch (err) {
      if ($("joinTeamModal")) $("joinTeamModal").classList.add("hidden");
      toast(err.message, "error");
    }
  }
  function bindEvents() {
    $("btnHomeBrand").addEventListener("click", () => {
      if (state.user) openDashboard();
    });
    if ($("btnBackDash")) $("btnBackDash").addEventListener("click", openDashboard);
    $("btnCopyRoomCode").addEventListener("click", copyRoomCode);
    if ($("btnLobbyCopy")) $("btnLobbyCopy").addEventListener("click", copyRoomCode);
    if ($("btnLobbyShare")) $("btnLobbyShare").addEventListener("click", shareInviteLink);
    if ($("btnRefreshPublicRooms")) $("btnRefreshPublicRooms").addEventListener("click", loadPublicRooms);

    const toggleSound = () => {
      state.soundEnabled = !state.soundEnabled;
      const label = state.soundEnabled ? "Sound: On" : "Sound: Off";
      if ($("btnToggleSound")) $("btnToggleSound").textContent = label;
      if ($("btnMenuSound")) $("btnMenuSound").textContent = label;
      if (state.soundEnabled) playTone("tap");
    };
    const changeVoiceLang = (val) => {
      unlockAudioAndVoice();
      state.voiceLang = val;
      if ($("voiceLangSelect")) $("voiceLangSelect").value = val;
      if ($("menuVoiceSelect")) $("menuVoiceSelect").value = val;
      if (val === "off") {
        if ("speechSynthesis" in window) window.speechSynthesis.cancel();
        toast("Auctioneer voice turned off", "info");
      } else {
        speakVoiceTest();
      }
    };
    const doLogout = async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch {
        // ignore
      }
      closeWs();
      state.user = null;
      state.roomCode = null;
      state.roomState = null;
      state.resumableRoom = null;
      if ($("resumeAuctionBanner")) $("resumeAuctionBanner").classList.add("hidden");
      if ($("resumeAuctionModal")) $("resumeAuctionModal").classList.add("hidden");
      showView("login");
    };

    // Hamburger Menu Drawer & Modals
    if ($("btnMenuToggle")) $("btnMenuToggle").addEventListener("click", () => openMenuDrawer(true));
    if ($("btnMenuClose")) $("btnMenuClose").addEventListener("click", () => openMenuDrawer(false));
    if ($("menuBackdrop")) $("menuBackdrop").addEventListener("click", () => openMenuDrawer(false));
    if ($("btnMenuSound")) $("btnMenuSound").addEventListener("click", toggleSound);
    if ($("menuVoiceSelect")) $("menuVoiceSelect").addEventListener("change", (e) => changeVoiceLang(e.target.value));
    if ($("btnMenuPurses")) $("btnMenuPurses").addEventListener("click", () => { openMenuDrawer(false); openAllPursesModal(); });
    if ($("btnCloseAllPurses")) $("btnCloseAllPurses").addEventListener("click", () => $("allPursesModal").classList.add("hidden"));
    if ($("btnOpenAllTeamsModal")) $("btnOpenAllTeamsModal").addEventListener("click", () => openAllTeamsInfoModal(null));
    if ($("btnCloseAllTeamsInfo")) $("btnCloseAllTeamsInfo").addEventListener("click", () => $("allTeamsInfoModal").classList.add("hidden"));
    if ($("allTeamsInfoModal")) {
      $("allTeamsInfoModal").addEventListener("click", (e) => {
        if (e.target === $("allTeamsInfoModal")) $("allTeamsInfoModal").classList.add("hidden");
      });
    }
    if ($("btnMenuShare")) $("btnMenuShare").addEventListener("click", () => { openMenuDrawer(false); shareInviteLink(); });
    if ($("liveStatsPill")) $("liveStatsPill").addEventListener("click", openLiveStatsModal);
    if ($("btnMenuLiveStats")) $("btnMenuLiveStats").addEventListener("click", () => { openMenuDrawer(false); openLiveStatsModal(); });
    if ($("btnCloseLiveStats")) $("btnCloseLiveStats").addEventListener("click", () => $("liveStatsModal").classList.add("hidden"));
    if ($("liveStatsModal")) {
      $("liveStatsModal").addEventListener("click", (e) => {
        if (e.target === $("liveStatsModal")) $("liveStatsModal").classList.add("hidden");
      });
    }
    if ($("btnMenuTips")) $("btnMenuTips").addEventListener("click", () => { openMenuDrawer(false); $("tipsModal").classList.remove("hidden"); });
    if ($("btnCloseTips")) $("btnCloseTips").addEventListener("click", () => $("tipsModal").classList.add("hidden"));
    const toggleHostPause = async () => {
      if (!state.roomCode) return;
      const paused = state.roomState && state.roomState.phase === "paused";
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/${paused ? "resume" : "pause"}`, {
          method: "POST",
        });
        if (paused && state.roomState && state.roomState.room) {
          const r = state.roomState.room;
          const myT = (state.roomState.teams || []).find((t) => t.user_id === (state.user && state.user.id));
          const hum = (state.roomState.teams || []).filter((t) => !t.is_bot).length;
          openResumeChoiceModal({
            room_code: r.room_code,
            name: r.name,
            auction_type: r.auction_type,
            max_players_per_team: r.max_players_per_team,
            team_count: r.team_count,
            status: "live",
            human_count: hum,
            my_team_short: myT ? myT.short_name : "HOST",
            my_team_logo: myT ? myT.logo_url : "/static/assets/auction_kings_logo.jpg?v=10",
          }, "resumed");
        }
      } catch (err) {
        toast(err.message, "error");
      }
    };
    const closeResumeModal = () => {
      if ($("resumeAuctionModal")) $("resumeAuctionModal").classList.add("hidden");
    };
    if ($("btnCloseResumeModal")) $("btnCloseResumeModal").addEventListener("click", closeResumeModal);
    if ($("resumeAuctionModal")) {
      $("resumeAuctionModal").addEventListener("click", (e) => {
        if (e.target === $("resumeAuctionModal")) closeResumeModal();
      });
    }
    if ($("btnResumeContinue")) {
      $("btnResumeContinue").addEventListener("click", () => {
        const mode = state.resumeModalMode;
        const target = state.resumableRoom;
        closeResumeModal();
        if (mode === "resumed") {
          return;
        }
        if (target && target.room_code) {
          enterRoom(target.room_code);
        }
      });
    }
    if ($("btnResumeCreateNew")) {
      $("btnResumeCreateNew").addEventListener("click", () => {
        closeResumeModal();
        openModeSelect({ skipResumeRefresh: false, promptResume: false });
        const grid = $("modeSelectGrid");
        if (grid) grid.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
    if ($("btnBannerResume")) {
      $("btnBannerResume").addEventListener("click", () => {
        if (state.resumableRoom && state.resumableRoom.room_code) {
          enterRoom(state.resumableRoom.room_code);
        }
      });
    }
    if ($("btnBannerNew")) {
      $("btnBannerNew").addEventListener("click", () => {
        const grid = $("modeSelectGrid");
        if (grid) grid.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
    const endAuctionHost = async () => {
      if (!state.roomCode) return;
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/end`, { method: "POST" });
        switchTab("judges");
      } catch (err) {
        toast(err.message, "error");
      }
    };
    const isFullscreenActive = () => Boolean(document.fullscreenElement || document.webkitFullscreenElement);
    const syncFullscreenBtn = () => {
      if ($("btnMenuFullscreen")) {
        $("btnMenuFullscreen").textContent = isFullscreenActive() ? "Full Screen: Exit" : "Full Screen: Enter";
      }
    };
    const toggleFullscreen = async () => {
      try {
        if (isFullscreenActive()) {
          if (document.exitFullscreen) await document.exitFullscreen();
          else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
        } else {
          const el = document.documentElement;
          if (el.requestFullscreen) await el.requestFullscreen();
          else if (el.webkitRequestFullscreen) el.webkitRequestFullscreen();
          else toast("Full screen is not supported on this browser", "info");
        }
      } catch {
        toast("Tap inside the page or open in browser to use Full Screen", "info");
      } finally {
        syncFullscreenBtn();
      }
    };
    if ($("btnMenuFullscreen")) {
      $("btnMenuFullscreen").addEventListener("click", () => { openMenuDrawer(false); toggleFullscreen(); });
    }
    document.addEventListener("fullscreenchange", syncFullscreenBtn);
    document.addEventListener("webkitfullscreenchange", syncFullscreenBtn);
    syncFullscreenBtn();

    if ($("btnMenuPause")) $("btnMenuPause").addEventListener("click", () => { openMenuDrawer(false); toggleHostPause(); });
    if ($("btnMenuToggleAiBid")) {
      $("btnMenuToggleAiBid").addEventListener("click", async () => {
        openMenuDrawer(false);
        if (!state.roomCode || !state.roomState || !state.roomState.room) return;
        const curOn = state.roomState.room.ai_bidding_enabled !== false;
        try {
          const res = await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/ai-bidding`, {
            method: "POST",
            body: JSON.stringify({ enabled: !curOn }),
          });
          toast(res.message || (!curOn ? "AI Team Bid: YES" : "AI Team Bid: NO"), "info");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }
    if ($("btnMenuEndAuction")) $("btnMenuEndAuction").addEventListener("click", () => { openMenuDrawer(false); endAuctionHost(); });
    if ($("btnMenuBack")) $("btnMenuBack").addEventListener("click", () => { openMenuDrawer(false); openDashboard(); });
    if ($("btnMenuChangeMode")) $("btnMenuChangeMode").addEventListener("click", () => { openMenuDrawer(false); openModeSelect({ promptResume: false }); });
    if ($("btnMenuExit")) $("btnMenuExit").addEventListener("click", () => { openMenuDrawer(false); doLogout(); });
    if ($("btnMenuExportPdf")) $("btnMenuExportPdf").addEventListener("click", () => { openMenuDrawer(false); if ($("btnSquadExportPdf")) $("btnSquadExportPdf").click(); });
    if ($("btnMenuExportDocx")) $("btnMenuExportDocx").addEventListener("click", () => { openMenuDrawer(false); if ($("btnSquadExportDocx")) $("btnSquadExportDocx").click(); });

    // Workflow strip jump buttons
    if ($("wfTradesBtn")) $("wfTradesBtn").addEventListener("click", () => switchTab("trades"));
    if ($("wfCapBtn")) $("wfCapBtn").addEventListener("click", () => switchTab("judges"));
    if ($("wfXiBtn")) $("wfXiBtn").addEventListener("click", () => switchTab("judges"));
    if ($("wfWinnerBtn")) $("wfWinnerBtn").addEventListener("click", () => switchTab("judges"));
    if ($("btnCompleteOpenTrades")) $("btnCompleteOpenTrades").addEventListener("click", () => switchTab("trades"));

    if ($("btnArenaSoldUnsold")) {
      $("btnArenaSoldUnsold").addEventListener("click", () => switchTab("sold"));
    }
    if ($("btnArenaUnsoldOnly")) {
      $("btnArenaUnsoldOnly").addEventListener("click", () => switchTab("unsold"));
    }
    if ($("btnArenaTeamSquads")) {
      $("btnArenaTeamSquads").addEventListener("click", () => switchTab("squads"));
    }
    if ($("btnDismissLowPurse")) {
      $("btnDismissLowPurse").addEventListener("click", () => {
        $("lowPurseAlertBanner").classList.add("hidden");
        clearLowPurseTimers();
        state.lowPurseBannerDismissedKey = state.lowPurseAlertedKey;
      });
    }

    const saveOwnerNameQuiet = async (showToast = true) => {
      if (!state.roomCode || !retSelectedTeamId || !$("lobbyOwnerInput")) return;
      const owner_name = $("lobbyOwnerInput").value.trim();
      if (!owner_name) return;
      const activeTeam = state.roomState && state.roomState.teams.find((t) => t.team_id === retSelectedTeamId);
      if (activeTeam && String(activeTeam.label || "").trim() === owner_name) return;
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/owner-name`, {
          method: "POST",
          body: JSON.stringify({ team_id: retSelectedTeamId, owner_name }),
        });
        if (showToast) toast(`Owner updated to ${owner_name}`, "sold");
      } catch (err) {
        if (showToast) toast(err.message, "error");
      }
    };
    if ($("btnSaveLobbyOwner")) {
      $("btnSaveLobbyOwner").addEventListener("click", () => saveOwnerNameQuiet(true));
    }
    if ($("lobbyOwnerInput")) {
      $("lobbyOwnerInput").addEventListener("change", () => saveOwnerNameQuiet(true));
    }

    if ($("voiceLangSelect")) {
      $("voiceLangSelect").addEventListener("change", (e) => changeVoiceLang(e.target.value));
    }

    if ($("btnTestVoice")) {
      $("btnTestVoice").addEventListener("click", speakVoiceTest);
    }

    if ($("btnToggleSound")) {
      $("btnToggleSound").addEventListener("click", toggleSound);
    }

    // Room visibility toggle (Public vs Private)
    if ($("roomVisibility")) {
      $("roomVisibility").addEventListener("change", () => {
        const isPub = $("roomVisibility").value === "public";
        if ($("roomPasswordWrap")) $("roomPasswordWrap").classList.toggle("hidden", isPub);
        if ($("roomPassword")) $("roomPassword").required = !isPub;
      });
    }

    // Mobile login & Guest login (both auto-continue any pending Room ID entered below Login!)
    const finishPostLogin = async (user) => {
      state.user = user;
      toast(`Welcome to Mock IPL Auction with Friends, ${state.user.display_name}!`, "sold");
      if (state.pendingJoin && state.pendingJoin.room_code) {
        const pj = state.pendingJoin;
        state.pendingJoin = null;
        if ($("joinLandingHint")) $("joinLandingHint").textContent = "";
        await openDashboard();
        await previewAndOpenJoinModal(pj.room_code, pj.password || "");
        return;
      }
      const prefilledCode = $("joinRoomCode") ? $("joinRoomCode").value.trim().toUpperCase() : "";
      if (prefilledCode) {
        const prefilledPw = $("joinRoomPassword") ? $("joinRoomPassword").value : "";
        await openDashboard();
        await previewAndOpenJoinModal(prefilledCode, prefilledPw);
        return;
      }
      openModeSelect({ promptResume: true });
    };

    $("loginForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("loginError").textContent = "";
      const mobile = $("loginMobile").value.trim();
      const display_name = $("loginName").value.trim();
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({ mobile, display_name }),
        });
        await finishPostLogin(res.user);
      } catch (err) {
        $("loginError").textContent = err.message;
      }
    });

    if ($("btnGuestLogin")) {
      $("btnGuestLogin").addEventListener("click", async () => {
        $("loginError").textContent = "";
        const btn = $("btnGuestLogin");
        const display_name = $("loginName") ? $("loginName").value.trim() : "";
        btn.disabled = true;
        try {
          const res = await api("/api/auth/guest", {
            method: "POST",
            body: JSON.stringify({ display_name: display_name || null }),
          });
          await finishPostLogin(res.user);
        } catch (err) {
          $("loginError").textContent = err.message;
        } finally {
          btn.disabled = false;
        }
      });
    }

    // Format Selection Page (shown after login)
    document.querySelectorAll("[data-pick-mode]").forEach((card) => {
      card.addEventListener("click", () => {
        selectCreateMode(card.dataset.pickMode);
      });
    });
    if ($("btnModeStartAuction")) {
      $("btnModeStartAuction").addEventListener("click", async () => {
        selectCreateMode(state.createMode || "mega");
        await openDashboard();
      });
    }
    if ($("btnChangeFormat")) {
      $("btnChangeFormat").addEventListener("click", () => openModeSelect({ promptResume: false }));
    }

    if ($("btnLogout")) {
      $("btnLogout").addEventListener("click", doLogout);
    }

    // Auction mode toggle (all 7 formats with fixed server-enforced purses)
    document.querySelectorAll(".mode-option[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectCreateMode(btn.dataset.mode);
      });
    });

    const validateRoomNameClient = (raw) => {
      const cleaned = String(raw || "").replace(/\s+/g, " ").trim();
      if (cleaned.length < 3 || cleaned.length > 50) {
        return "Enter a proper room name (3–50 characters).";
      }
      const letters = cleaned.match(/[A-Za-z]/g) || [];
      if (letters.length < 3) {
        return "Room name must contain at least 3 real letters (e.g., 'Weekend Mega Auction').";
      }
      if (!/^[A-Za-z0-9][A-Za-z0-9 &'\-.,()]*$/.test(cleaned)) {
        return "Room name can only use letters, numbers, spaces, and basic punctuation.";
      }
      if (new Set(letters.map((c) => c.toLowerCase())).size < 2 || /(.)\1{3,}/.test(cleaned.toLowerCase())) {
        return "Enter a proper room name without repeated character spam.";
      }
      const bad = new Set(["asdf", "asdff", "qwerty", "qwert", "zxcv", "zxcvb", "abc", "abcd", "abcde", "xyz", "aaa", "bbb", "ccc", "xxx", "none", "null", "na", "n/a", "test", "testing", "room", "name", "team"]);
      if (bad.has(cleaned.toLowerCase())) {
        return "Please enter a proper, descriptive auction room name.";
      }
      return null;
    };

    if ($("roomAiBid")) {
      $("roomAiBid").addEventListener("change", () => {
        const isYes = $("roomAiBid").value !== "no";
        if ($("roomBotDifficulty")) $("roomBotDifficulty").disabled = !isYes;
        if ($("roomAiBidHint")) {
          $("roomAiBidHint").textContent = isYes
            ? "Unfilled teams bid using AI"
            : "AI bidding OFF — only human players bid";
          $("roomAiBidHint").style.color = isYes ? "var(--text-secondary)" : "#fca5a5";
        }
      });
    }

    // Create Public / Private room
    $("createRoomForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("createRoomError").textContent = "";
      const roomNameVal = $("roomName").value.trim();
      const nameErr = validateRoomNameClient(roomNameVal);
      if (nameErr) {
        $("createRoomError").textContent = nameErr;
        toast(nameErr, "error");
        $("roomName").focus();
        return;
      }
      if (!state.selectedCreateTeamId) {
        $("createRoomError").textContent = "Please pick a franchise first";
        toast("Please pick a franchise first", "error");
        return;
      }
      const is_public = $("roomVisibility") ? $("roomVisibility").value === "public" : false;
      const bot_difficulty = $("roomBotDifficulty") ? $("roomBotDifficulty").value : "medium";
      const ai_bidding_enabled = $("roomAiBid") ? $("roomAiBid").value !== "no" : true;
      try {
        const payload = {
          name: roomNameVal,
          room_code: $("roomCustomCode").value.trim() || null,
          password: is_public ? "" : $("roomPassword").value,
          auction_type: state.createMode,
          team_count: Number($("roomTeamCount").value),
          bid_timer_seconds: Number($("roomTimer").value),
          team_id: state.selectedCreateTeamId,
          owner_name: $("createOwnerName").value.trim() || null,
          is_public,
          bot_difficulty,
          ai_bidding_enabled,
        };
        const res = await api("/api/rooms/create", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        toast(is_public ? `Public Room ${res.room_code} is LIVE!` : `Private Room ${res.room_code} created!`, "sold");
        $("roomPassword").value = "";
        await enterRoom(res.room_code);
      } catch (err) {
        $("createRoomError").textContent = err.message;
        toast(err.message, "error");
      }
    });

    // Join preview (from Landing Page below Login)
    $("joinPreviewForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const room_code = $("joinRoomCode").value.trim().toUpperCase();
      const password = $("joinRoomPassword").value;
      if (!room_code) {
        toast("Enter a Room ID", "error");
        return;
      }
      if (!state.user) {
        state.pendingJoin = { room_code, password };
        if ($("joinLandingHint")) {
          $("joinLandingHint").textContent = `Room ${room_code} saved! Enter your mobile number above to login and join.`;
        }
        toast(`Please login above first to join Room ${room_code}`, "info");
        if ($("loginMobile")) $("loginMobile").focus();
        window.scrollTo({ top: 0, behavior: "smooth" });
        return;
      }
      await previewAndOpenJoinModal(room_code, password);
    });

    if ($("btnCloseJoinModal")) {
      $("btnCloseJoinModal").addEventListener("click", () => {
        if ($("joinTeamModal")) $("joinTeamModal").classList.add("hidden");
      });
    }

    $("btnConfirmJoin").addEventListener("click", async () => {
      if (!state.joinPreview || !state.selectedJoinTeamId) return;
      try {
        const res = await api("/api/rooms/join", {
          method: "POST",
          body: JSON.stringify({
            room_code: state.joinPreview.room_code,
            password: state.joinPreview.password,
            team_id: state.selectedJoinTeamId,
            owner_name: $("joinOwnerName").value.trim() || null,
          }),
        });
        if ($("joinRoomPassword")) $("joinRoomPassword").value = "";
        if ($("joinRoomCode")) $("joinRoomCode").value = "";
        if ($("joinTeamModal")) $("joinTeamModal").classList.add("hidden");
        state.joinPreview = null;
        await enterRoom(res.room_code);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Room actions
    $("btnStartAuction").addEventListener("click", async () => {
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/start`, { method: "POST" });
      } catch (err) {
        toast(err.message, "error");
      }
    });

    if ($("btnSkipIntro")) {
      $("btnSkipIntro").addEventListener("click", async () => {
        if ("speechSynthesis" in window) {
          speechQueue.length = 0;
          speechActive = false;
          window.speechSynthesis.cancel();
        }
        const rs = state.roomState;
        const isHost = rs && state.user && Number(rs.room.host_user_id) === Number(state.user.id);
        state.introDismissedLocal = true;
        if ($("auctionIntroCard")) $("auctionIntroCard").classList.add("hidden");
        if (isHost && rs && rs.phase === "intro") {
          try {
            await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/skip-intro`, { method: "POST" });
          } catch (err) {
            toast(err.message, "error");
          }
        }
      });
    }

    const submitBid = async (targetAmount = null) => {
      if (!state.roomCode || state.bidInFlight) return;
      const rs = state.roomState;
      if (!rs || rs.phase !== "bidding" || !rs.current_player) return;
      state.bidInFlight = true;
      const paddleBtn = $("btnPlaceBid");
      if (paddleBtn) {
        paddleBtn.classList.remove("paddle-pop");
        void paddleBtn.offsetWidth;
        paddleBtn.classList.add("paddle-pop");
      }
      try {
        const body = targetAmount !== null ? { amount_cr: targetAmount } : {};
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/bid`, {
          method: "POST",
          body: JSON.stringify(body),
        });
      } catch (err) {
        toast(err.message, "error");
      } finally {
        setTimeout(() => {
          state.bidInFlight = false;
        }, 180);
      }
    };

    $("btnPlaceBid").addEventListener("click", () => submitBid(null));

    if ($("btnHostPause")) $("btnHostPause").addEventListener("click", toggleHostPause);
    if ($("btnHostEndAuction")) $("btnHostEndAuction").addEventListener("click", endAuctionHost);

    // Trade Window dropdowns, live preview & submit
    ["tradeFromTeam", "tradeToTeam"].forEach((id) => {
      if ($(id)) {
        $(id).addEventListener("change", () => {
          if (id === "tradeFromTeam" && $("tradeGivenPlayer")) $("tradeGivenPlayer").value = "";
          if (id === "tradeToTeam" && $("tradeReceivedPlayer")) $("tradeReceivedPlayer").value = "";
          if (state.roomState) {
            const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
            renderTradesTab(state.roomState, isHost);
          }
        });
      }
    });
    ["tradeGivenPlayer", "tradeReceivedPlayer", "tradeCashDirection", "tradeDealMode"].forEach((id) => {
      if ($(id)) $(id).addEventListener("change", updateTradePreview);
    });
    if ($("tradeCashCr")) {
      $("tradeCashCr").addEventListener("input", updateTradePreview);
      $("tradeCashCr").addEventListener("change", updateTradePreview);
    }
    if ($("tradeForm")) {
      $("tradeForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.roomCode) return;
        try {
          const payload = {
            from_team_id: Number($("tradeFromTeam").value),
            to_team_id: Number($("tradeToTeam").value),
            player_given_id: $("tradeGivenPlayer").value ? Number($("tradeGivenPlayer").value) : null,
            player_received_id: $("tradeReceivedPlayer").value ? Number($("tradeReceivedPlayer").value) : null,
            cash_cr: Math.max(0, Number($("tradeCashCr").value || 0)),
            cash_direction: $("tradeCashDirection") ? $("tradeCashDirection").value : "to_to_from",
            deal_mode: $("tradeDealMode") ? $("tradeDealMode").value : "notebook",
          };
          const res = await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/trades`, {
            method: "POST",
            body: JSON.stringify(payload),
          });
          if ($("tradeGivenPlayer")) $("tradeGivenPlayer").value = "";
          if ($("tradeReceivedPlayer")) $("tradeReceivedPlayer").value = "";
          if ($("tradeCashCr")) $("tradeCashCr").value = "0";
          updateTradePreview();
          toast(`Trade executed: ${res.summary}`, "sold");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    const submitSkip = async () => {
      if (!state.roomCode) return;
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/skip`, { method: "POST" });
        toast("Passed for your team — other teams can keep bidding", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    };
    if ($("btnSkipPlayer")) $("btnSkipPlayer").addEventListener("click", submitSkip);
    if ($("btnMobileSkip")) $("btnMobileSkip").addEventListener("click", submitSkip);

    const triggerAccel = async () => {
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/accelerated`, { method: "POST" });
        switchTab("stage");
      } catch (err) {
        toast(err.message, "error");
      }
    };
    $("btnStartAccelerated").addEventListener("click", triggerAccel);
    $("btnCompleteAccel").addEventListener("click", triggerAccel);
    $("btnCompleteViewSquads").addEventListener("click", () => switchTab("squads"));
    $("btnCompleteOpenJudges").addEventListener("click", () => switchTab("judges"));

    // One-Click Big Jump Bid buttons inside Menu Drawer (+50L, +1Cr, +2Cr, +5Cr)
    document.querySelectorAll(".jump-bid-btn").forEach((jb) => {
      jb.addEventListener("click", async () => {
        const rs = state.roomState;
        if (!rs || rs.phase !== "bidding" || !rs.current_player) return;
        const baseRef = rs.current_bid_cr !== null && rs.current_bid_cr !== undefined
          ? Number(rs.current_bid_cr)
          : Number(rs.current_player.base_price_cr);
        const target = Math.round((baseRef + Number(jb.dataset.jump || 0)) * 100) / 100;
        openMenuDrawer(false);
        await submitBid(target);
      });
    });

    // Download Complete All-Teams Squads (PDF & Word .docx)
    const triggerExport = (fmt) => {
      if (!state.roomCode) return;
      const url = `/api/rooms/${encodeURIComponent(state.roomCode)}/export/${fmt}`;
      const a = document.createElement("a");
      a.href = url;
      a.download = `Mock_IPL_Auction_with_Friends_${state.roomCode}_Squads.${fmt}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      toast(`Downloading ${fmt.toUpperCase()} squad report...`, "sold");
    };
    ["btnSquadExportPdf", "btnCompleteExportPdf", "btnJudgeExportPdf"].forEach((id) => {
      if ($(id)) $(id).addEventListener("click", () => triggerExport("pdf"));
    });
    ["btnSquadExportDocx", "btnCompleteExportDocx", "btnJudgeExportDocx"].forEach((id) => {
      if ($(id)) $(id).addEventListener("click", () => triggerExport("docx"));
    });

    $("btnAutoScoreJudges").addEventListener("click", async () => {
      try {
        await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/judges/auto-score`, { method: "POST" });
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btnMobileBid").addEventListener("click", () => submitBid(null));

    $("retTeamSelect").addEventListener("change", (e) => {
      retSelectedTeamId = Number(e.target.value);
      retFilterMode = "team"; // Default to showing ONLY this team's players (e.g. RR -> RR only)
      retSearchQuery = "";
      if ($("retSearchInput")) $("retSearchInput").value = "";
      const rs = state.roomState;
      const tObj = rs && rs.teams.find((t) => t.team_id === retSelectedTeamId);
      retDraftItems = tObj && tObj.retentions ? tObj.retentions.map((x) => ({ player_id: x.player_id, salary_cr: x.salary_cr })) : [];
      if (rs) {
        const isHost = state.user && rs.room.host_user_id === state.user.id;
        renderLobbyRetentions(rs, isHost);
      }
    });

    if ($("btnRetFilterTeam")) {
      $("btnRetFilterTeam").addEventListener("click", () => {
        retFilterMode = "team";
        if (state.roomState) {
          const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
          renderLobbyRetentions(state.roomState, isHost);
        }
      });
    }

    if ($("btnRetFilterAll")) {
      $("btnRetFilterAll").addEventListener("click", () => {
        retFilterMode = "all";
        if (state.roomState) {
          const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
          renderLobbyRetentions(state.roomState, isHost);
        }
      });
    }

    $("retSearchInput").addEventListener("input", (e) => {
      retSearchQuery = (e.target.value || "").trim().toLowerCase();
      if (state.roomState) {
        const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
        renderLobbyRetentions(state.roomState, isHost);
      }
    });

    if ($("btnRetAddPlayer")) {
      $("btnRetAddPlayer").addEventListener("click", () => {
        const rs = state.roomState;
        if (!rs || !$("retPlayerSelect")) return;
        addRetentionDraftPlayer(Number($("retPlayerSelect").value || 0), rs);
      });
    }

    $("btnRetSaveTeam").addEventListener("click", async () => {
      if (!state.roomCode || !retSelectedTeamId) return;
      await saveOwnerNameQuiet(false);
      const rs = state.roomState;
      const isMega = rs && rs.room.auction_type === "mega";
      const defaultSlabs = isMega ? DEFAULT_MEGA_SLABS : DEFAULT_MINI_SLABS;
      const slabs = (rs && rs.retention_rules && rs.retention_rules.fixed_slabs) || defaultSlabs;
      const payloadItems = retDraftItems.map((item, idx) => ({
        player_id: item.player_id,
        salary_cr: Number(slabs[idx] ?? 5),
      }));
      try {
        const res = await api(`/api/rooms/${encodeURIComponent(state.roomCode)}/retentions`, {
          method: "POST",
          body: JSON.stringify({
            team_id: retSelectedTeamId,
            retentions: payloadItems,
          }),
        });
        toast(`Saved ${res.retained_count} retention(s) · ${fmtCr(res.remaining_purse_cr)} available for auction!`, "sold");
        if (res.remaining_purse_cr <= LOW_PURSE_THRESHOLD_CR && rs) {
          const tObj = rs.teams.find((t) => t.team_id === retSelectedTeamId);
          if (tObj) {
            triggerLowPurseAlert({ ...tObj, remaining_purse_cr: res.remaining_purse_cr, squad_count: res.retained_count });
          }
        }
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("judgeTeamSelect").addEventListener("change", (e) => {
      state.selectedJudgeTeamId = Number(e.target.value);
      if (state.roomState) {
        const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
        renderJudgesTab(state.roomState, isHost);
      }
    });

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Filters
    ["soldFilterTeam", "soldFilterSet", "soldFilterRole"].forEach((id) => {
      $(id).addEventListener("change", () => {
        if (state.roomState) renderSoldTab(state.roomState);
      });
    });
    $("unsoldFilterSet").addEventListener("change", () => {
      if (state.roomState) {
        const isHost = state.user && state.roomState.room.host_user_id === state.user.id;
        renderUnsoldTab(state.roomState, isHost);
      }
    });
  }

  function renderJoinTeamPicker() {
    const teams = (state.joinPreview && state.joinPreview.open_teams) || [];
    const box = $("joinTeamPicker");
    box.innerHTML = teams
      .map(
        (t) => `
        <button type="button" class="team-pick ${state.selectedJoinTeamId === t.id ? "active" : ""}" data-team-id="${t.id}" title="${esc(t.name)}">
          <img src="${esc(t.logo_url)}" alt="${esc(t.short_name)}">
          <span>${esc(t.short_name)}</span>
        </button>`
      )
      .join("");
    box.querySelectorAll(".team-pick").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedJoinTeamId = Number(btn.dataset.teamId);
        renderJoinTeamPicker();
      });
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
