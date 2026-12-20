import type { ClusterHealth } from "./api";

const minutes = (since: number) => Math.max(1, Math.round((Date.now() / 1000 - since) / 60));

/** The cluster's own health (D109): k3s's charts failing, and the known k3s fixes the
 *  app has applied. Nothing shown when all is well and nothing was needed. */
export default function Health({ h }: { h?: ClusterHealth }) {
  if (!h || (!h.fixes.length && !h.failing.length && !h.error)) return null;
  return (
    <section aria-labelledby="health-title">
      <h2 id="health-title">Health</h2>
      {h.failing.length > 0 && (
        <div role="alert">
          <p>
            <strong>Charts failing:</strong> k3s retries a failing chart at once, which loads the nodes. Its reason is on the
            Helm charts list, on the Apps tab.
          </p>
          <ul>
            {h.failing.map((f) => (
              <li key={`${f.namespace}/${f.chart}`}>
                <code>{f.chart}</code>: {f.status} for {minutes(f.since)} min
                {f.attempts > 0 && <>, tried {f.attempts} more times</>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {h.fixes.length > 0 && (
        <>
          <p>Known k3s problems worked round by the app (they&apos;re taken away again once k3s fixes them):</p>
          <ul>
            {h.fixes.map((f) => (
              <li key={`${f.fix}:${f.chart}`}>
                <code>{f.chart}</code>: {f.title} (
                <a href={f.link} target="_blank" rel="noreferrer">
                  the k3s issue
                </a>
                )
              </li>
            ))}
          </ul>
        </>
      )}
      {h.error && <p className="muted">Last check: {h.error}</p>}
    </section>
  );
}
