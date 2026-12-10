let apiKey = "";

/** Keep the OpenAI key in memory only; every scoped API call carries its hash. */
export function setApiKey(key: string): void {
  apiKey = key.trim();
}

export function apiHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  if (apiKey) headers.set("X-PaperAudit-Key", apiKey);
  return headers;
}

export function apiFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  return fetch(input, { ...init, headers: apiHeaders(init.headers) });
}

/** Download an artifact through authenticated fetch (keeps the key out of URLs). */
export async function downloadArtifact(url: string, filename: string): Promise<void> {
  const response = await apiFetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
}
