import { Badge, Card, CardTitle } from "@/components/ui";
import { fetchControlPlaneReady, fetchGatewayReady } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function StatusPage() {
  const [gateway, controlPlane] = await Promise.all([
    fetchGatewayReady(),
    fetchControlPlaneReady(),
  ]);

  const rows = [
    { name: "Gateway (data plane)", result: gateway },
    { name: "Control plane", result: controlPlane },
  ];

  return (
    <div className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">Service status</h1>
        <p className="text-sm text-muted-foreground">
          Readiness as reported by each service. Readiness checks the dependencies that the service
          needs to serve traffic.
        </p>
      </header>

      <div className="grid gap-4 md:grid-cols-2">
        {rows.map(({ name, result }) => (
          <Card key={name}>
            <div className="flex items-center justify-between">
              <CardTitle>{name}</CardTitle>
              <Badge
                tone={!result.ok ? "danger" : result.data.status === "ok" ? "success" : "warning"}
              >
                {!result.ok ? "unreachable" : result.data.status}
              </Badge>
            </div>
            {result.ok ? (
              <dl className="mt-4 space-y-2 text-sm">
                {Object.entries(result.data.checks ?? {}).map(([check, detail]) => (
                  <div key={check} className="flex items-center justify-between gap-3">
                    <dt className="text-muted-foreground">{check}</dt>
                    <dd className="font-mono text-xs">
                      {detail.ok ? "ok" : (detail.error ?? "failing")}
                      {detail.required ? "" : " (optional)"}
                    </dd>
                  </div>
                ))}
                {Object.keys(result.data.checks ?? {}).length === 0 ? (
                  <div className="text-muted-foreground">No checks reported.</div>
                ) : null}
              </dl>
            ) : (
              <p className="mt-4 text-sm text-muted-foreground">
                Could not reach the service: {result.error}
              </p>
            )}
          </Card>
        ))}
      </div>

      <Card>
        <CardTitle>Readiness rules</CardTitle>
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          <li>
            Gateway readiness needs PostgreSQL and Redis. A trace-stream failure does not fail it.
          </li>
          <li>Control-plane readiness needs PostgreSQL and Redis.</li>
          <li>Liveness only proves that the process answers.</li>
        </ul>
      </Card>
    </div>
  );
}
