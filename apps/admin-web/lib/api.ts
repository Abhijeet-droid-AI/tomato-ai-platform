/**
 * Server-side fetch helpers. The browser never calls internal service URLs directly,
 * and it never receives secrets. Route handlers proxy the admin API in Milestone 7.
 */

export type ServiceStatus = {
  status: string;
  service: string;
  checks?: Record<string, { ok: boolean; required: boolean; error: string | null }>;
  version?: string;
};

export type PlatformStatus = {
  service: string;
  version: string;
  environment: string;
  eval_hooks_enabled: boolean;
  providers_configured: string[];
  capabilities: Record<string, boolean>;
};

const CONTROL_PLANE_URL = process.env.CONTROL_PLANE_INTERNAL_URL ?? "http://localhost:8001";
const GATEWAY_URL = process.env.GATEWAY_INTERNAL_URL ?? "http://localhost:8000";

async function getJson<T>(
  url: string,
): Promise<{ ok: true; data: T } | { ok: false; error: string }> {
  try {
    const response = await fetch(url, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
      headers: { accept: "application/json" },
    });
    if (!response.ok) {
      return { ok: false, error: `HTTP ${response.status}` };
    }
    return { ok: true, data: (await response.json()) as T };
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.name : "unreachable" };
  }
}

export async function fetchPlatformStatus() {
  return getJson<PlatformStatus>(`${CONTROL_PLANE_URL}/api/admin/system/status`);
}

export async function fetchGatewayReady() {
  return getJson<ServiceStatus>(`${GATEWAY_URL}/health/ready`);
}

export async function fetchControlPlaneReady() {
  return getJson<ServiceStatus>(`${CONTROL_PLANE_URL}/health/ready`);
}
