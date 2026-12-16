interface Props {
  pcts: (number | null)[]; // the player's win% after each ply
  selected: number;
  onSelect: (ply: number) => void;
}

const W = 320;
const H = 90;

/** The player's win% across the game. */
export function WinGraph({ pcts, selected, onSelect }: Props) {
  const n = Math.max(pcts.length, 1);
  const x = (ply: number) => (ply / n) * W;
  const y = (pct: number) => H - (pct / 100) * H;
  const points: string[] = [`${x(0)},${y(50)}`];
  pcts.forEach((pct, i) => {
    if (pct !== null) points.push(`${x(i + 1)},${y(pct)}`);
  });
  return (
    <svg className="win-graph" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Your win% across the game">
      <line x1={0} x2={W} y1={y(50)} y2={y(50)} className="midline" />
      <polyline points={points.join(" ")} className="trend" />
      {selected > 0 && <line x1={x(selected)} x2={x(selected)} y1={0} y2={H} className="cursor" />}
      {pcts.map((pct, i) =>
        pct === null ? null : (
          <circle key={i} cx={x(i + 1)} cy={y(pct)} r={3} className="point" onClick={() => onSelect(i + 1)}>
            <title>{`Ply ${i + 1}: ${pct}%`}</title>
          </circle>
        ),
      )}
    </svg>
  );
}
