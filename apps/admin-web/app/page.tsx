import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";

import { Badge, Card, CardTitle, Metric } from "@/components/ui";
import { fetchControlPlaneReady, fetchGatewayReady, fetchPlatformStatus } from "@/lib/api";

export const dynamic = "force-dynamic";

function StatusIcon({ ok }: { ok: boolean }) {
  return ok ? (
    <CheckCircle2 className="h-4 w-4 text-success" aria-hidden />
  ) : (
    <XCircle className="h-4 w-4 text-destructive" aria-hidden />
  );
}

export default async function OverviewPage() {
  const [platform, gateway, controlPlane] = await Promise.all([
    fetchPlatformStatus(),
    fetchGatewayReady(),
    fetchControlPlaneReady(),
  ]);

  const providerNames = platform.ok ? platform.data.providers_configured : [];
  const gatewayChecks = gateway.ok ? (gateway.data.checks ?? {}) : {};
  const controlChecks = controlPlane.ok ? (controlPlane.data.checks ?? {}) : {};

  return (
    <div className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
        <p className="max-w-2xl text-sm text-muted-foreground">
          Live service health for this deployment. Request, spend and latency dashboards appear once
          the gateway and trace pipeline are enabled.
        </p>
      </header>

      {!platform.ok ? (
        <div className="flex items-start gap-3 rounded-lg border border-destructive/30 bg-destructive/5 p-4 text-sm">
          <AlertTriangle className="mt-0.5 h-4 w-4 text-destructive" aria-hidden />
          <div>
            <div className="font-medium">Control plane unreachable</div>
            <div className="mt-0.5 text-muted-foreground">
              The portal could not read platform status ({platform.error}). Start the stack with{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">
                docker compose up --build
              </code>
              .
            </div>
          </div>
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardTitle>Gateway</CardTitle>
          <div className="mt-3 flex items-center gap-2">
            <StatusIcon ok={gateway.ok && gateway.data.status === "ok"} />
            <span className="text-sm">
              {gateway.ok ? (gateway.data.status === "ok" ? "Ready" : "Degraded") : "Unreachable"}
            </span>
          </div>
          <div className="mt-3 space-y-1 text-xs text-muted-foreground">
            {Object.entries(gatewayChecks).length === 0 ? (
              <div>No health detail available.</div>
            ) : (
              Object.entries(gatewayChecks).map(([name, check]) => (
                <div key={name} className="flex items-center justify-between gap-2">
                  <span className="capitalize">{name}</span>
                  <Badge tone={check.ok ? "success" : check.required ? "danger" : "warning"}>
                    {check.ok ? "ok" : (check.error ?? "down")}
                  </Badge>
                </div>
              ))
            )}
          </div>
        </Card>

        <Card>
          <CardTitle>Control plane</CardTitle>
          <div className="mt-3 flex items-center gap-2">
            <StatusIcon ok={controlPlane.ok && controlPlane.data.status === "ok"} />
            <span className="text-sm">
              {controlPlane.ok
                ? controlPlane.data.status === "ok"
                  ? "Ready"
                  : "Degraded"
                : "Unreachable"}
            </span>
          </div>
          <div className="mt-3 space-y-1 text-xs text-muted-foreground">
            {Object.entries(controlChecks).length === 0 ? (
              <div>No health detail available.</div>
            ) : (
              Object.entries(controlChecks).map(([name, check]) => (
                <div key={name} className="flex items-center justify-between gap-2">
                  <span className="capitalize">{name}</span>
                  <Badge tone={check.ok ? "success" : check.required ? "danger" : "warning"}>
                    {check.ok ? "ok" : (check.error ?? "down")}
                  </Badge>
                </div>
              ))
            )}
          </div>
        </Card>

        <Card>
          <CardTitle>Providers</CardTitle>
          <div className="mt-3 flex flex-wrap gap-2">
            {["openai", "gemini"].map((name) => (
              <Badge key={name} tone={providerNames.includes(name) ? "success" : "neutral"}>
                {name} · {providerNames.includes(name) ? "credential set" : "not configured"}
              </Badge>
            ))}
          </div>
          <p className="mt-3 text-xs text-muted-foreground">
            A provider is usable only when its API key is set. Keys are read from the environment
            and never shown in this portal.
          </p>
        </Card>

        <Card>
          <CardTitle>Deployment</CardTitle>
          <div className="mt-3 space-y-3">
            <Metric
              label="Environment"
              value={platform.ok ? platform.data.environment : "unknown"}
            />
            <Metric
              label="Version"
              value={platform.ok ? platform.data.version : "unknown"}
              hint="control plane"
            />
          </div>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardTitle>Capability checklist</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            Derived from the running configuration. A capability is shown as available only when its
            settings are enabled on this deployment.
          </p>
          <ul className="mt-4 grid gap-2 sm:grid-cols-2">
            {platform.ok
              ? Object.entries(platform.data.capabilities).map(([name, enabled]) => (
                  <li
                    key={name}
                    className="flex items-center justify-between rounded-md border px-3 py-2 text-sm"
                  >
                    <span className="capitalize">{name.replaceAll("_", " ")}</span>
                    <Badge tone={enabled ? "success" : "neutral"}>
                      {enabled ? "enabled" : "planned"}
                    </Badge>
                  </li>
                ))
              : null}
          </ul>
        </Card>

        <Card>
          <CardTitle>Evaluator hooks</CardTitle>
          <div className="mt-3">
            {platform.ok && platform.data.eval_hooks_enabled ? (
              <Badge tone="warning">enabled</Badge>
            ) : (
              <Badge tone="neutral">disabled</Badge>
            )}
          </div>
          <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
            When enabled, <code className="font-mono">POST /api/eval/team</code> can create a team
            and key without admin login, and the chaos header becomes active. Keep it off outside
            evaluation deployments.
          </p>
        </Card>
      </div>
    </div>
  );
}
