const DEFAULT_BACKEND_URL = "http://127.0.0.1:8765";

function normalizeBaseUrl(url) {
  return (url || DEFAULT_BACKEND_URL).trim().replace(/\/+$/, "");
}

async function checkHealth(backendUrl) {
  const base = normalizeBaseUrl(backendUrl);
  console.log("[claim-checker] Checking server health:", `${base}/health`);
  const response = await fetch(`${base}/health`, { method: "GET" });
  if (!response.ok) {
    throw new Error(`Server returned ${response.status}`);
  }
  const data = await response.json();
  console.log("[claim-checker] Server health OK:", data);
  return data;
}

async function factCheckPage({ backendUrl, pageTitle, pageUrl, pageText }) {
  const base = normalizeBaseUrl(backendUrl);
  console.log("[claim-checker] Sending fact-check request:", {
    url: `${base}/api/fact-check`,
    pageTitle,
    pageUrl,
    textLength: pageText?.length || 0,
  });
  let response;
  try {
    response = await fetch(`${base}/api/fact-check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pageTitle, pageUrl, pageText }),
    });
  } catch (err) {
    console.error("[claim-checker] Failed to reach backend server:", err);
    throw new Error(
      `Cannot reach local Claim Checker server at ${base}. Start it with: claim-checker-server`
    );
  }

  console.log("[claim-checker] Backend responded with status:", response.status);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data?.ok) {
    console.error("[claim-checker] Fact-check error payload:", data);
    throw new Error(data?.error || `Server error (${response.status})`);
  }

  console.log("[claim-checker] Fact-check complete:", {
    model: data.result?.model,
    overallScore: data.result?.overall_score,
    claimsCount: data.result?.claims?.length || 0,
  });
  return data.result;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "CHECK_HEALTH") {
    checkHealth(message.backendUrl)
      .then((health) => sendResponse({ ok: true, health }))
      .catch((err) => sendResponse({ ok: false, error: err.message || String(err) }));
    return true;
  }

  if (message?.type === "FACT_CHECK_PAGE") {
    factCheckPage(message.payload)
      .then((result) => sendResponse({ ok: true, result }))
      .catch((err) => sendResponse({ ok: false, error: err.message || String(err) }));
    return true;
  }

  return false;
});
