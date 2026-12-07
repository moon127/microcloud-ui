/** A meter that turns amber from 60% and red from 85% (the browser colours it). */
export default function Gauge({ value, label }: { value: number; label: string }) {
  return <meter min={0} max={100} low={60} high={85} optimum={0} value={Math.min(value, 100)} aria-label={label} />;
}
