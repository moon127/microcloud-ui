import { useMemo, type ReactNode } from "react";
import { useSearchParams } from "react-router";

/** A value kept in the address (?name=), so a filtered or sorted list can be linked to and
 *  survives Back (D115 U3.12). Replaces the entry: typing isn't a history step. */
export function useParam(name: string): [string, (v: string) => void] {
  const [params, setParams] = useParams();
  return [params.get(name) ?? "", (v: string) => setParams({ [name]: v })];
}

/** The address's values, and a setter that changes several in one step: react-router
 *  builds each update from the address as rendered, so two in a row lose the first (review). */
function useParams(): [URLSearchParams, (values: Record<string, string>) => void] {
  const [params, setParams] = useSearchParams();
  const set = (values: Record<string, string>) =>
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        for (const [k, v] of Object.entries(values)) {
          if (v) next.set(k, v);
          else next.delete(k);
        }
        return next;
      },
      { replace: true },
    );
  return [params, set];
}

type Value = string | number | null | undefined;

/** Rows sorted by a column chosen by clicking its header, kept in the address as
 *  ?sort=<key>&dir=desc. Unknown values sort last either way. */
export function useSort<T>(rows: T[], keys: Record<string, (r: T) => Value>, fallback = "") {
  const [params, setParams] = useParams();
  const sort = params.get("sort") ?? "";
  const dir = params.get("dir") ?? "";
  const key = Object.hasOwn(keys, sort) ? sort : fallback; // not ?sort=__proto__ (review)
  const desc = dir === "desc";
  const sorted = useMemo(() => {
    const get = keys[key];
    if (!get) return rows;
    const blank = (v: Value) => v === null || v === undefined || v === "";
    return [...rows].sort((a, b) => {
      const x = get(a);
      const y = get(b);
      if (blank(x) || blank(y)) return blank(x) === blank(y) ? 0 : blank(x) ? 1 : -1;
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true });
      return desc ? -c : c;
    });
    // keys is a fresh object each render; the getters don't change meaning
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, key, desc]);
  /** A header cell that sorts by ``k``: clicking it again reverses it. */
  const th = (k: string, children: ReactNode, className?: string) => {
    const on = key === k;
    return (
      <th key={k} className={className} aria-sort={on ? (desc ? "descending" : "ascending") : undefined}>
        <button
          type="button"
          className="sort"
          onClick={() => {
            setParams(on ? { dir: desc ? "" : "desc" } : { sort: k, dir: "" });
          }}
        >
          {children}
          <span aria-hidden="true" className={on ? undefined : "sort-hint"}>
            {on ? (desc ? " ▼" : " ▲") : " ↕"}
          </span>
        </button>
      </th>
    );
  };
  return { sorted, th };
}
