import { useState } from "react";
import Status from "../../Status";
import { instanceLevel } from "../../instanceStatus";
import Tabs from "../../Tabs";
import { tabPanel } from "../../tabPanel";
import { useParams, useSearchParams } from "react-router";
import { fetchInstance } from "../../api";
import { useActions } from "../../actions";
import { MemberLink } from "../../links";
import { useApi } from "../../useApi";
import Actions from "./Actions";
import BackupsTab from "./BackupsTab";
import ConfigTab from "./ConfigTab";
import ConsoleTab from "./ConsoleTab";
import FilesTab from "./FilesTab";
import HostDevicesTab from "./HostDevicesTab";
import Graphs from "./Graphs";
import LogsTab from "./LogsTab";
import SnapshotsTab from "./SnapshotsTab";
import Summary from "./Summary";
import { addresses, agentDown } from "./state";
import { useAccess } from "../../access";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "config", label: "Configuration" },
  { id: "console", label: "Console" },
  { id: "files", label: "Files" },
  { id: "snapshots", label: "Snapshots" },
  { id: "backups", label: "Backups" },
  { id: "host", label: "Host devices" },
  { id: "logs", label: "Logs" },
] as const;

export default function InstancePage() {
  const { project = "default", name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const { version } = useActions();
  const access = useAccess();
  // files and consoles can expose secrets: they need the operate right (D81)
  const tabs = TABS.filter((t) => (t.id !== "console" && t.id !== "files") || access.can(project, "operate"));
  const tab = tabs.find((t) => t.id === params.get("tab"))?.id ?? "overview";
  // while a VM's agent or an instance's addresses are on their way, look again every few
  // seconds, so the notice goes and Terminal appears without a reload (review)
  const [waiting, setWaiting] = useState(false);
  const info = useApi(`instance:${project}/${name}:${version}`, () => fetchInstance(project, name), waiting ? 5_000 : undefined);
  const inst = info.data;
  const nic = !!inst && Object.values(inst.expanded_devices ?? {}).some((d) => d.type === "nic");
  const wait = !!inst && (agentDown(inst) || (nic && inst.status === "Running" && addresses(inst).length === 0));
  if (wait !== waiting) setWaiting(wait);
  const show = (id: string, mode?: string) => {
    const next = new URLSearchParams(params);
    next.set("tab", id);
    if (mode) next.set("mode", mode);
    else next.delete("mode");
    setParams(next);
  };
  const operate = access.can(project, "operate");

  return (
    <>
      <h1>
        {project === "default" ? name : `${project}/${name}`}
        {inst && (
          <span className="muted">
            {" "}
            {inst.type === "virtual-machine" ? "VM" : "container"} · <Status level={instanceLevel(inst.status)}>{inst.status}</Status>
            {inst.location && inst.location !== "none" && (
              <>
                {" "}
                · on <MemberLink name={inst.location} />
              </>
            )}
          </span>
        )}
      </h1>
      {info.error && <p role="alert">{info.error}</p>}
      {inst && <Summary inst={inst} />}
      {inst && agentDown(inst) && (
        <p className="notice" role="status">
          {operate ? (
            <>
              The VM&apos;s agent isn&apos;t answering yet, so there&apos;s no terminal or file browser. It starts with the
              VM&apos;s OS, if the OS has it; until then use the <strong>Text console</strong> or{" "}
              <strong>Graphical console</strong> on the Console tab.
            </>
          ) : (
            // a viewer has no consoles to be sent to (review)
            <>The VM&apos;s agent isn&apos;t answering yet, so some of its details aren&apos;t known.</>
          )}
        </p>
      )}
      {inst && <Actions inst={inst} onTerminal={() => show("console", "terminal")} />}
      <Tabs name="instance" label="Instance sections" tabs={tabs} current={tab} onSelect={(id) => show(id)} />
      <div {...tabPanel("instance", tab)}>
        {tab === "overview" && <Graphs project={project} name={name} />}
        {tab === "config" && inst && <ConfigTab inst={inst} />}
        {tab === "console" && inst && <ConsoleTab key={`${inst.status}:${agentDown(inst)}`} inst={inst} />}
        {tab === "files" && inst && <FilesTab inst={inst} />}
        {tab === "snapshots" && inst && <SnapshotsTab inst={inst} />}
        {tab === "backups" && inst && <BackupsTab inst={inst} />}
        {tab === "host" && inst && <HostDevicesTab inst={inst} />}
        {tab === "logs" && <LogsTab project={project} name={name} />}
      </div>
    </>
  );
}
