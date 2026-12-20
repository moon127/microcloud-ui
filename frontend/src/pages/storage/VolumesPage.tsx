import { useParam, useSort } from "../../sortable";
import SeeAlso from "../../SeeAlso";
import ProjectScope from "../../ProjectScope";
import { useState } from "react";
import { useCanWrite } from "../../shared";
import SharedNote from "../../SharedNote";
import { Link, useNavigate } from "react-router";
import { createVolume, fetchMembers, fetchStoragePools, fetchVolumes, volumeTarget, type NewVolume, type PoolDriver } from "../../api";
import { useAccess } from "../../access";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { formatBytes } from "../../format";
import { useCurrentProject } from "../../project";
import { useApi } from "../../useApi";
import { volumePath } from "./paths";
import { LOCAL, memberNames } from "./request";
import KubeClaim from "./KubeClaim";
import UploadVolume from "./UploadVolume";

export default function VolumesPage() {
  const { version } = useActions();
  const project = useCurrentProject();
  const { data, error } = useApi(`volumes:${project}:${version}`, () => fetchVolumes(project), 60_000);
  const [poolParam, setPool] = useParam("pool"); // in the address (D115 U3.12)
  const [creating, setCreating] = useState(false);
  const [uploading, setUploading] = useState<"backup" | "iso" | null>(null);
  const pools = [...new Set((data ?? []).map((v) => v.pool))];
  // a pool this project has no volumes on (an old link, another project) filters nothing (review)
  const pool = pools.length > 1 && pools.includes(poolParam) ? poolParam : "";
  const { sorted: shown, th } = useSort(
    (data ?? []).filter((v) => !pool || v.pool === pool),
    {
      name: (v) => v.name,
      pool: (v) => v.pool,
      content: (v) => v.content_type,
      size: (v) => bytes(v.config.size),
      member: (v) => volumeTarget(v) ?? "",
      used: (v) => (v.used_by ?? []).length,
    },
  );
  const write = useCanWrite(project, "manage", "storage.volumes");
  const cluster = useAccess().cluster; // Storage pools is global roles' (D115 review)
  return (
    <>
      <h1>Custom volumes in {project}</h1>
      <ProjectScope />
      {write.shared && <SharedNote project={project} kind="storage.volumes" />}
      {write.can && (
        <p className="actions">
            <button type="button" className="primary" onClick={() => setCreating(true)}>
              Create volume
            </button>
            <button type="button" onClick={() => setUploading("backup")}>
              Import backup
            </button>
            <button type="button" onClick={() => setUploading("iso")}>
              Upload ISO
            </button>
        </p>
      )}
      <SeeAlso links={cluster ? [{ to: "/storage", label: "Storage pools" }] : []} />
      {pools.length > 1 && (
        <label className="field">
          Pool
          <select value={pool} onChange={(e) => setPool(e.target.value)}>
            <option value="">All</option>
            {pools.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </label>
      )}
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading…</p>}
      {data && data.length === 0 && <p>No custom volumes.</p>}
      {shown.length > 0 && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {th("name", "Name")}
                {th("pool", "Pool")}
                {th("content", "Content")}
                {th("size", "Size")}
                {th("member", "Member")}
                {th("used", "Used by", "num")}
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((v) => (
                <tr key={`${v.pool}/${v.name}/${v.location}`}>
                  <td>
                    <Link to={volumePath(project, v.pool, v.name, volumeTarget(v))}>{v.name}</Link>
                  </td>
                  <td>{v.pool}</td>
                  <td>{v.content_type}</td>
                  {/* an ISO's size is in bytes */}
                  <td>{/^\d+$/.test(v.config.size ?? "") ? formatBytes(Number(v.config.size)) : v.config.size || "–"}</td>
                  <td>{volumeTarget(v) ?? "–"}</td>
                  <td className="num">{(v.used_by ?? []).length}</td>
                  <td>{v.kubernetes ? <KubeClaim k={v.kubernetes} /> : v.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {creating && <CreateVolumeDialog project={project} onClose={() => setCreating(false)} />}
      {uploading && <UploadVolume kind={uploading} project={project} onClose={() => setUploading(null)} />}
    </>
  );
}

function CreateVolumeDialog({ project, onClose }: { project: string; onClose: () => void }) {
  const { run } = useActions();
  const navigate = useNavigate();
  const pools = useApi("pools", fetchStoragePools);
  const members = useApi("members", fetchMembers);
  const [name, setName] = useState("");
  const [pool, setPool] = useState("");
  const [content, setContent] = useState<"filesystem" | "block">("filesystem");
  const [size, setSize] = useState("");
  const [target, setTarget] = useState("");
  const [description, setDescription] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const usable = (pools.data ?? []).filter((p) => p.driver !== "cephobject");
  const chosen = usable.find((p) => p.name === (pool || usable[0]?.name));
  const local = !!chosen && LOCAL.has(chosen.driver as PoolDriver);
  const cephfs = chosen?.driver === "cephfs";
  const names = memberNames(members.data, chosen);
  const many = names.length > 1;
  return (
    <Confirm
      title={`New volume in ${project}`}
      confirmLabel="Create"
      onCancel={onClose}
      onConfirm={() => {
        if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(name.trim())) return setProblem("Name: letters, digits, dots, dashes and underscores");
        if (!chosen) return setProblem("Choose a pool");
        onClose();
        const body: NewVolume = {
          name: name.trim(),
          pool: chosen.name,
          project,
          content_type: cephfs ? ("filesystem" as const) : content,
          description: description.trim(),
          config: size.trim() ? { size: size.trim() } : ({} as Record<string, string>),
          ...(local && many && target ? { target } : {}),
        };
        void run(`Create volume ${body.name}`, () => createVolume(body)).then(
          (ok) => ok && navigate(volumePath(project, body.pool, body.name, body.target)),
        );
      }}
    >
      <label className="field">
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="field">
        Pool
        <select value={chosen?.name ?? ""} onChange={(e) => setPool(e.target.value)}>
          {usable.map((p) => (
            <option key={p.name} value={p.name}>
              {p.name} ({p.driver})
            </option>
          ))}
        </select>
      </label>
      {local && many && (
        <label className="field">
          Member
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">The one answering the request</option>
            {names.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </label>
      )}
      {!cephfs && (
        <fieldset className="inline" aria-label="Content type">
          <label>
            <input type="radio" checked={content === "filesystem"} onChange={() => setContent("filesystem")} /> Filesystem
          </label>
          <label>
            <input type="radio" checked={content === "block"} onChange={() => setContent("block")} /> Block (VMs)
          </label>
        </fieldset>
      )}
      <label className="field">
        Size
        <input placeholder="pool default" value={size} onChange={(e) => setSize(e.target.value)} />
      </label>
      <label className="field">
        Description
        <input value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      {problem && <p role="alert">{problem}</p>}
    </Confirm>
  );
}

/** A volume's size setting as bytes, for sorting: "40GiB", "500MB" or plain bytes. */
function bytes(size?: string): number | null {
  const m = /^(\d+(?:\.\d+)?)\s*([KMGTP]?)(i?)B?$/i.exec(size ?? "");
  if (!m) return null;
  const power = " KMGTP".indexOf(m[2].toUpperCase() || " ");
  return Number(m[1]) * (m[3] ? 1024 : 1000) ** power;
}
