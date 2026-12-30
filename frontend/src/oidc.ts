type OidcDiscovery = {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
};

type TokenResponse = {
  access_token: string;
  token_type: string;
  expires_in?: number;
};

const issuer = import.meta.env.VITE_OIDC_ISSUER ?? "";
const clientId = import.meta.env.VITE_OIDC_CLIENT_ID ?? "";
const audience = import.meta.env.VITE_OIDC_AUDIENCE ?? "";
const redirectUri = import.meta.env.VITE_OIDC_REDIRECT_URI ?? window.location.origin + window.location.pathname;
const configured = Boolean(issuer && clientId && redirectUri);
const STATE_KEY = "satory.oidc.state";
const VERIFIER_KEY = "satory.oidc.verifier";
let discoveryPromise: Promise<OidcDiscovery> | null = null;
let accessToken: string | null = null;
let expiresAt = 0;

function randomBase64Url(bytes = 32): string {
  const data = crypto.getRandomValues(new Uint8Array(bytes));
  let binary = "";
  for (const byte of data) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function challengeFor(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  let binary = "";
  for (const byte of new Uint8Array(digest)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function secureEndpoint(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.hostname === "localhost" || url.hostname === "127.0.0.1";
  } catch {
    return false;
  }
}

export async function fetchOidcDiscovery(
  issuerUrl: string,
  fetcher: typeof fetch = fetch,
): Promise<OidcDiscovery> {
  if (!secureEndpoint(issuerUrl)) {
    throw new Error("OIDC issuer must use HTTPS (or localhost for development).");
  }
  const discoveryUrl = issuerUrl.endsWith("/")
    ? issuerUrl + ".well-known/openid-configuration"
    : issuerUrl + "/.well-known/openid-configuration";
  const response = await fetcher(discoveryUrl, {
    headers: { Accept: "application/json" },
    credentials: "omit",
  });
  if (!response.ok) throw new Error("Не удалось получить OIDC discovery document.");
  const data = await response.json() as Partial<OidcDiscovery>;
  if (data.issuer !== issuerUrl || !secureEndpoint(data.authorization_endpoint) ||
      !secureEndpoint(data.token_endpoint)) {
    throw new Error("OIDC discovery document содержит недопустимые endpoint или issuer.");
  }
  return data as OidcDiscovery;
}

async function discovery(): Promise<OidcDiscovery> {
  if (!configured) throw new Error("OIDC не настроен: задайте VITE_OIDC_ISSUER и VITE_OIDC_CLIENT_ID.");
  if (!secureEndpoint(issuer)) throw new Error("OIDC issuer must use HTTPS (or localhost for development).");
  discoveryPromise ??= fetchOidcDiscovery(issuer).catch((error: unknown) => {
    discoveryPromise = null;
    throw error;
  });
  return discoveryPromise;
}

export function isOidcConfigured(): boolean {
  return configured;
}

export async function beginSignIn(): Promise<void> {
  const metadata = await discovery();
  const state = randomBase64Url();
  const verifier = randomBase64Url(48);
  sessionStorage.setItem(STATE_KEY, state);
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  const url = new URL(metadata.authorization_endpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", clientId);
  url.searchParams.set("redirect_uri", redirectUri);
  url.searchParams.set("scope", "openid profile");
  url.searchParams.set("state", state);
  url.searchParams.set("code_challenge", await challengeFor(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  if (audience) url.searchParams.set("resource", audience);
  window.location.assign(url.toString());
}

export async function completeSignIn(): Promise<boolean> {
  const params = new URLSearchParams(window.location.search);
  const code = params.get("code");
  const providerError = params.get("error");
  if (providerError) {
    sessionStorage.removeItem(STATE_KEY);
    sessionStorage.removeItem(VERIFIER_KEY);
    window.history.replaceState({}, document.title, window.location.pathname);
    throw new Error("OIDC authorization was rejected by the identity provider.");
  }
  if (!code) return false;
  const state = params.get("state");
  const expectedState = sessionStorage.getItem(STATE_KEY);
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  window.history.replaceState({}, document.title, window.location.pathname);
  if (!state || !expectedState || state !== expectedState || !verifier) {
    throw new Error("OIDC state validation failed.");
  }
  const metadata = await discovery();
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: clientId,
    code,
    redirect_uri: redirectUri,
    code_verifier: verifier,
  });
  const response = await fetch(metadata.token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body,
    credentials: "omit",
  });
  if (!response.ok) throw new Error("OIDC token exchange failed.");
  const token = await response.json() as Partial<TokenResponse>;
  const expiresIn = Number(token.expires_in ?? 300);
  if (typeof token.access_token !== "string" || !token.access_token ||
      token.token_type?.toLowerCase() !== "bearer" ||
      !Number.isFinite(expiresIn) || expiresIn <= 0) {
    throw new Error("OIDC provider returned an invalid bearer token response.");
  }
  accessToken = token.access_token;
  expiresAt = Date.now() + expiresIn * 1000;
  return true;
}

export function getAccessToken(): string | null {
  if (!accessToken || expiresAt <= Date.now() + 30_000) {
    accessToken = null;
    expiresAt = 0;
    return null;
  }
  return accessToken;
}

export function signOut(): void {
  accessToken = null;
  expiresAt = 0;
}
