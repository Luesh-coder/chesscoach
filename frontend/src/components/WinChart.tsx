import type { ChartPoint } from "../walkthrough/stepper";

interface Props {
  points: ChartPoint[];
  without: number | null; // win% with the strongest other move
  current: number;
  onSelect: (index: number) => void;
}

const W = 360;
const TOP = 110; // win% area
const BARS = 50; // material area
const H = TOP + BARS;
const MAX_MATERIAL = 10;

/** The mover's win% along the line, against the best other move, with material below. */
export function WinChart({ points, without, current, onSelect }: Props) {
  const n = Math.max(points.length - 1, 1);
  const x = (i: number) => 12 + (i / n) * (W - 24);
  const y = (pct: number) => TOP - 6 - (pct / 100) * (TOP - 12);
  const zero = TOP + BARS / 2;
  const barH = (m: number) => (Math.max(-MAX_MATERIAL, Math.min(MAX_MATERIAL, m)) / MAX_MATERIAL) * (BARS / 2 - 4);
  return (
    <svg className="win-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Win% and material along the line">
      <line x1={0} x2={W} y1={y(50)} y2={y(50)} className="midline" />
      {without !== null && (
        <>
          <line x1={0} x2={W} y1={y(without)} y2={y(without)} className="without" />
          <text x={W - 4} y={y(without) - 4} textAnchor="end" className="label">
            without the move: {without}%
          </text>
        </>
      )}
      <polyline points={points.map((p, i) => `${x(i)},${y(p.pct)}`).join(" ")} className="trend" />
      <line x1={0} x2={W} y1={zero} y2={zero} className="midline" />
      {points.map((p, i) => (
        <g key={p.ply} onClick={() => onSelect(i)} className={i === current ? "current" : undefined}>
          <rect
            x={x(i) - 5}
            width={10}
            y={p.material >= 0 ? zero - barH(p.material) : zero}
            height={Math.abs(barH(p.material))}
            className={p.material >= 0 ? "material up" : "material down"}
          />
          <circle cx={x(i)} cy={y(p.pct)} r={i === current ? 5 : 3} className="point">
            <title>{`${p.pct}% · material ${p.material > 0 ? "+" : ""}${p.material}`}</title>
          </circle>
        </g>
      ))}
    </svg>
  );
}
