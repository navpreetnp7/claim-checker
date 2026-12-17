const DEFAULT_BACKEND_URL = "http://127.0.0.1:8765";
const MAX_PAGE_CHARS = 28000;
const STREAM_INTERVAL_MS = 28;
const STREAM_CHARS_PER_TICK = 3;

const toggleSettingsBtn = document.getElementById("toggleSettingsBtn");
const settingsPanel = document.getElementById("settingsPanel");
const backendUrlInput = document.getElementById("backendUrlInput");
const saveUrlBtn = document.getElementById("saveUrlBtn");
const urlStatus = document.getElementById("urlStatus");
const serverStatusBadge = document.getElementById("serverStatusBadge");

const DEFAULT_TOP_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"];

const pageTitleEl = document.getElementById("pageTitle");
const modelSelector = document.getElementById("modelSelector");
const scanBtn = document.getElementById("scanBtn");
const loadingState = document.getElementById("loadingState");
const loadingTitle = document.getElementById("loadingTitle");
const errorState = document.getElementById("errorState");

const resultsContainer = document.getElementById("resultsContainer");
const overallScoreBadge = document.getElementById("overallScoreBadge");
const overallScoreValue = document.getElementById("overallScoreValue");
const overallSummary = document.getElementById("overallSummary");
const claimsCount = document.getElementById("claimsCount");
const claimsList = document.getElementById("claimsList");
const groundingSection = document.getElementById("groundingSection");
const groundingList = document.getElementById("groundingList");

let activeTab = null;
let availableModels = [...DEFAULT_TOP_MODELS];
let selectedModel = DEFAULT_TOP_MODELS[0];

function getScoreClass(score) {
  const num = Number(score);
  if (Number.isNaN(num)) return "score-mid";
  if (num >= 7.5) return "score-high";
  if (num >= 4.5) return "score-mid";
  return "score-low";
}

function showError(message) {
  errorState.textContent = message;
  errorState.classList.remove("hidden");
}

function clearError() {
  errorState.textContent = "";
  errorState.classList.add("hidden");
}

function setLoading(isLoading, titleText = "Scanning webpage text...") {
  loadingTitle.textContent = titleText;
  loadingState.classList.toggle("hidden", !isLoading);
  scanBtn.disabled = isLoading;
  modelSelector.querySelectorAll(".model-btn").forEach((btn) => {
    btn.disabled = isLoading;
  });
}

function renderModelButtons(models) {
  const topTwo = Array.isArray(models) && models.length > 0
    ? models.slice(0, 2)
    : [...DEFAULT_TOP_MODELS];
  availableModels = topTwo;

  if (!availableModels.includes(selectedModel)) {
    selectedModel = availableModels[0];
  }

  modelSelector.innerHTML = "";
  for (const modelName of availableModels) {
    const btn = document.createElement("button");
    btn.type = "button";
    const isActive = modelName === selectedModel;
    btn.className = `model-btn${isActive ? " active" : ""}`;
    btn.dataset.model = modelName;
    btn.setAttribute("aria-pressed", String(isActive));
    btn.textContent = modelName;
    btn.title = `Use ${modelName}`;
    btn.addEventListener("click", async () => {
      selectedModel = modelName;
      renderModelButtons(availableModels);
      await chrome.storage.local.set({ selectedModel });
    });
    modelSelector.appendChild(btn);
  }
}

function streamText(targetEl, text) {
  const full = text || "";
  if (!full) {
    targetEl.textContent = "";
    return Promise.resolve();
  }

  return new Promise((resolve) => {
    let index = 0;
    targetEl.textContent = "";
    targetEl.classList.add("stream-cursor");

    const timerId = setInterval(() => {
      index = Math.min(index + STREAM_CHARS_PER_TICK, full.length);
      targetEl.textContent = full.slice(0, index);
      if (index >= full.length) {
        clearInterval(timerId);
        targetEl.classList.remove("stream-cursor");
        resolve();
      }
    }, STREAM_INTERVAL_MS);
  });
}

function createDetailParagraph(label, value, streamTarget = false) {
  const p = document.createElement("p");
  p.className = "claim-detail";
  const strong = document.createElement("strong");
  strong.textContent = `${label}: `;
  p.appendChild(strong);
  const span = document.createElement("span");
  span.textContent = streamTarget ? "" : value || "N/A";
  p.appendChild(span);
  return { p, span };
}

function isSafeHttpUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

async function refreshServerStatus(backendUrl) {
  serverStatusBadge.className = "server-badge server-checking";
  serverStatusBadge.textContent = "Checking...";

  const res = await chrome.runtime.sendMessage({
    type: "CHECK_HEALTH",
    backendUrl,
  });

  if (res?.ok) {
    serverStatusBadge.className = "server-badge server-online";
    serverStatusBadge.textContent = ".env Connected";
    if (Array.isArray(res.health?.models) && res.health.models.length > 0) {
      renderModelButtons(res.health.models);
    }
  } else {
    serverStatusBadge.className = "server-badge server-offline";
    serverStatusBadge.textContent = "Server Offline";
  }
}

async function renderResults(result, { animate = false } = {}) {
  resultsContainer.classList.remove("hidden");

  const overallNum = Number(result.overall_score);
  overallScoreValue.textContent = Number.isNaN(overallNum)
    ? "--"
    : Number.isInteger(overallNum)
      ? String(overallNum)
      : overallNum.toFixed(1);

  overallScoreBadge.className = `overall-score ${getScoreClass(overallNum)}`;
  const summaryText =
    result.summary || "Completed fact-check of the webpage.";

  const claims = Array.isArray(result.claims) ? result.claims : [];
  claimsCount.textContent = String(claims.length);
  claimsList.innerHTML = "";

  const groundingSources = Array.isArray(result.groundingSources)
    ? result.groundingSources.filter((s) => s?.url && isSafeHttpUrl(s.url))
    : [];

  groundingList.innerHTML = "";
  if (groundingSources.length > 0) {
    groundingSection.classList.remove("hidden");
    for (const src of groundingSources) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = src.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = src.title || src.url;
      li.appendChild(a);
      groundingList.appendChild(li);
    }
  } else {
    groundingSection.classList.add("hidden");
  }

  if (animate) {
    await streamText(overallSummary, summaryText);
  } else {
    overallSummary.textContent = summaryText;
  }

  if (claims.length === 0) {
    const emptyCard = document.createElement("div");
    emptyCard.className = "card";
    emptyCard.textContent =
      "No specific verifiable factual claims were detected on this page.";
    claimsList.appendChild(emptyCard);
    return;
  }

  for (const item of claims) {
    const card = document.createElement("article");
    card.className = "claim-card";

    const topRow = document.createElement("div");
    topRow.className = "claim-top";

    const verdictBadge = document.createElement("span");
    const scoreClass = getScoreClass(item.score);
    verdictBadge.className = `verdict-badge ${scoreClass}`;
    verdictBadge.textContent = item.verdict || "Unverified";

    const scorePill = document.createElement("span");
    scorePill.className = `claim-score-pill ${scoreClass}`;
    const scoreText =
      item.score !== undefined && item.score !== null ? `${item.score}/10` : "--/10";
    scorePill.textContent = scoreText;

    topRow.appendChild(verdictBadge);
    topRow.appendChild(scorePill);
    card.appendChild(topRow);

    const claimEl = document.createElement("p");
    claimEl.className = "claim-text";
    claimEl.textContent = animate ? "" : item.claim || "";
    card.appendChild(claimEl);

    const verifyDetail = createDetailParagraph(
      "Needs verification",
      item.needs_verification,
      animate
    );
    card.appendChild(verifyDetail.p);

    const evidenceDetail = createDetailParagraph(
      "Evidence",
      item.evidence_comparison,
      animate
    );
    card.appendChild(evidenceDetail.p);

    const citations = Array.isArray(item.citations) ? item.citations : [];
    const validCitations = citations.filter((c) => c?.url && isSafeHttpUrl(c.url));
    if (validCitations.length > 0) {
      const citationsRow = document.createElement("div");
      citationsRow.className = "citations";
      for (const cite of validCitations) {
        const link = document.createElement("a");
        link.className = "citation-link";
        link.href = cite.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = cite.title || cite.url;
        link.title = cite.url;
        citationsRow.appendChild(link);
      }
      card.appendChild(citationsRow);
    }

    claimsList.appendChild(card);

    if (animate) {
      await streamText(claimEl, item.claim || "");
      await streamText(verifyDetail.span, item.needs_verification || "N/A");
      await streamText(evidenceDetail.span, item.evidence_comparison || "N/A");
    }
  }
}

function extractPageTextInTab() {
  const removeSelector = [
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "nav",
    "header",
    "footer",
    "aside",
    "[role='navigation']",
    "[role='banner']",
    "[role='contentinfo']",
    "[aria-hidden='true']",
    "[hidden]",
  ].join(", ");

  const cleanElementText = (el) => {
    const clone = el.cloneNode(true);
    clone.querySelectorAll(removeSelector).forEach((node) => node.remove());
    const raw = clone.innerText || clone.textContent || "";
    return raw.replace(/\s+/g, " ").trim();
  };

  // Prefer the main article/content container so navigation menus don't crowd out the article
  const contentCandidates = Array.from(
    document.querySelectorAll("article, main, [role='main']")
  );
  let bestText = "";
  for (const candidate of contentCandidates) {
    const text = cleanElementText(candidate);
    if (text.length > bestText.length) {
      bestText = text;
    }
  }

  if (bestText.length >= 200) {
    const headline = (document.querySelector("h1")?.innerText || "").trim();
    if (headline && !bestText.includes(headline)) {
      return `${headline}\n\n${bestText}`;
    }
    return bestText;
  }

  return cleanElementText(document.body);
}

async function init() {
  const [{ backendUrl, selectedModel: storedModel }, tabs] = await Promise.all([
    chrome.storage.local.get(["backendUrl", "selectedModel"]),
    chrome.tabs.query({ active: true, currentWindow: true }),
  ]);

  if (storedModel) {
    selectedModel = storedModel;
  }
  renderModelButtons(availableModels);

  const effectiveUrl = backendUrl || DEFAULT_BACKEND_URL;
  backendUrlInput.value = effectiveUrl;
  refreshServerStatus(effectiveUrl);

  activeTab = tabs[0] || null;
  pageTitleEl.textContent = activeTab?.title || activeTab?.url || "Unknown page";

  if (activeTab?.url) {
    const cacheKey = `lastResult:${activeTab.url}`;
    const cached = await chrome.storage.local.get([cacheKey]);
    if (cached[cacheKey]) {
      renderResults(cached[cacheKey]);
    }
  }
}

toggleSettingsBtn.addEventListener("click", () => {
  settingsPanel.classList.toggle("hidden");
});

saveUrlBtn.addEventListener("click", async () => {
  const url = backendUrlInput.value.trim() || DEFAULT_BACKEND_URL;
  await chrome.storage.local.set({ backendUrl: url });
  urlStatus.textContent = "Server URL saved.";
  await refreshServerStatus(url);
  setTimeout(() => settingsPanel.classList.add("hidden"), 600);
});

scanBtn.addEventListener("click", async () => {
  clearError();

  const { backendUrl } = await chrome.storage.local.get(["backendUrl"]);
  const effectiveUrl = backendUrl || DEFAULT_BACKEND_URL;

  if (!activeTab?.id || !activeTab.url || !isSafeHttpUrl(activeTab.url)) {
    showError(
      "Cannot scan this page. Open a standard http:// or https:// webpage."
    );
    return;
  }

  setLoading(true, "Scanning webpage text...");
  resultsContainer.classList.add("hidden");

  try {
    const injectionResults = await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      func: extractPageTextInTab,
    });

    const fullText = injectionResults?.[0]?.result || "";
    if (!fullText || fullText.length < 30) {
      throw new Error("Not enough readable text found on this webpage.");
    }

    const pageText = fullText.slice(0, MAX_PAGE_CHARS);
    setLoading(true, "Connecting to .env backend...");

    const base = effectiveUrl.trim().replace(/\/+$/, "");
    let response;
    try {
      response = await fetch(`${base}/api/fact-check/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pageTitle: activeTab.title || "",
          pageUrl: activeTab.url || "",
          pageText,
          model: selectedModel,
        }),
      });
    } catch {
      throw new Error(
        `Cannot reach local Claim Checker server at ${base}. Start it with: claim-checker-server`
      );
    }

    if (!response.ok || !response.body) {
      const errBody = await response.json().catch(() => ({}));
      throw new Error(errBody?.error || `Server error (${response.status})`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let sseBuffer = "";
    let finalResult = null;

    while (true) {
      const { value, done } = await reader.read();
      if (value) {
        sseBuffer += decoder.decode(value, { stream: !done });
      }
      if (done) {
        sseBuffer += decoder.decode();
      }

      const frames = sseBuffer.split("\n\n");
      sseBuffer = done ? "" : frames.pop() || "";

      for (const frame of frames) {
        if (!frame.trim()) continue;
        const dataLine = frame
          .split("\n")
          .find((line) => line.startsWith("data: "));
        if (!dataLine) continue;

        const event = JSON.parse(dataLine.slice(6));
        if (event.type === "status") {
          loadingTitle.textContent = event.message || "Generating analysis...";
        } else if (event.type === "chunk") {
          loadingTitle.textContent = "Receiving fact-check analysis...";
        } else if (event.type === "error") {
          throw new Error(event.error || "Streaming fact-check failed.");
        } else if (event.type === "done") {
          finalResult = event.result;
          break;
        }
      }

      if (finalResult || done) {
        if (finalResult) {
          reader.cancel().catch(() => {});
        }
        break;
      }
    }

    if (!finalResult) {
      throw new Error("Stream ended before a final fact-check result was received.");
    }

    setLoading(false);

    await chrome.storage.local.set({
      [`lastResult:${activeTab.url}`]: finalResult,
    });

    await renderResults(finalResult, { animate: true });
  } catch (err) {
    showError(err.message || "An unexpected error occurred.");
  } finally {
    setLoading(false);
    refreshServerStatus(effectiveUrl);
  }
});

init();
