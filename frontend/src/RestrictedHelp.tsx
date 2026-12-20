/** The one plain explanation of a restricted project (D115 U4.22), wherever the word
 *  appears: what it is, and which of the app's features want one. docs/GLOSSARY.md's row
 *  says the same. */
export default function RestrictedHelp() {
  return (
    <details className="restricted-help">
      <summary>What&apos;s a restricted project?</summary>
      <div className="muted">
        <p>
          One where LXD itself refuses, by default, anything that could reach the member, such as privileged containers, host
          folders and devices, and containers inside containers (LXD&apos;s <code>restricted=true</code>). That&apos;s what makes it
          safe to give people a role in the project. Snapshots and backups are blocked too, unless you allow them. Each of these
          can be allowed again on the project&apos;s Restrictions, at the cost of that protection.
        </p>
        <ul>
          <li>
            <strong>Project operator or admin:</strong> needs one.
          </li>
          <li>
            <strong>Kubernetes:</strong> needs an unrestricted project of its own, for now.
          </li>
          <li>
            <strong>Disaster recovery:</strong> offers to restrict a project before protecting it, with its snapshots allowed.
          </li>
        </ul>
      </div>
    </details>
  );
}
