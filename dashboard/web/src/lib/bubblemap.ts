// The smart-money map's layout (components/SmartMoneyMap.tsx): a small,
// DETERMINISTIC force layout written here rather than a dependency.
//
// Deterministic because the map re-reads every minute: a layout seeded by
// Math.random would shuffle every bubble on each refresh, and a wallet the
// owner had found by its place would be somewhere else. A FIRST layout is
// seeded by size rank and the address; every later one starts from the
// last one's places (`prev`), so a bag whose size moved only nudges its
// bubble and a new wallet only nudges its neighbours.
//
// Position-based relaxation, a fixed number of passes over at most ~60
// wallets: collisions push every pair apart, a gentle gravity keeps the
// cloud centred, and the box clamps it. Pure: no DOM, no React.

export interface MapNode {
  id: string;
  r: number;
  kind: "wallet";
}

export interface Placed { x: number; y: number }

/** A stable number in [0, 1) from a string (FNV-1a). */
export function hash01(s: string, seed = 0): number {
  let h = (2166136261 ^ seed) >>> 0;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return (h >>> 0) / 4294967296;
}

/** Bubble radii from position sizes: area tracks dollars (sqrt), inside
 *  [min, max]; an unknown size is the smallest bubble, never a guess.
 *  Shrunk together when the cloud would not fit the box. */
export function radii(sizes: (number | null)[], w: number, h: number): number[] {
  const short = Math.min(w, h);
  const rMax = Math.max(22, Math.min(64, short * 0.15));
  const rMin = Math.max(10, Math.min(16, short * 0.04));
  const known = sizes.filter((s): s is number => s !== null && s > 0);
  const top = known.length ? Math.max(...known) : 0;
  const rs = sizes.map((s) => (s && s > 0 && top > 0
    ? rMin + (rMax - rMin) * Math.sqrt(s / top) : rMin));
  // The bubbles' area against the box, ONE factor for every radius (so
  // sizes stay comparable): past about a third they cannot all sit
  // without overlapping, so they shrink; a handful of wallets in a big box
  // grow, up to 1.8x, so the map is a map and not a dot in the middle.
  const area = rs.reduce((t, r) => t + Math.PI * (r + 4) * (r + 4), 0);
  const room = 0.34 * w * h;
  const k = Math.min(1.8, Math.sqrt(room / Math.max(area, 1)));
  return rs.map((r) => Math.max(7, Math.min(short * 0.2, r * k)));
}

/** Lay the nodes out. `prev` is the LAST layout's places (the component
 *  keeps them across the minute's refresh): a node in it starts where it
 *  was and the relaxation runs WARM (collisions and the box
 *  only), so a bag whose size changed only nudges its bubble. Without it, a
 *  start slot by size rank swapped two bubbles across the map whenever
 *  their bags changed rank --
 *  value now for open bags, cost for closed ones, so every price move. */
export function layout(nodes: MapNode[], w: number, h: number,
                       passes = 300, prev?: Map<string, Placed>): Map<string, Placed> {
  const cx = w / 2;
  const cy = h / 2;
  const xs = new Float64Array(nodes.length);
  const ys = new Float64Array(nodes.length);
  const kept = new Set<number>();

  // Wallets on a golden-angle spiral, biggest at the centre; the address
  // jitters the angle so two maps of the same sizes do not look stamped.
  const wallets = nodes.map((n, i) => ({ n, i })).filter((o) => o.n.kind === "wallet")
    .sort((p, q) => q.n.r - p.n.r || (p.n.id < q.n.id ? -1 : 1));
  const meanD = wallets.length
    ? wallets.reduce((t, o) => t + o.n.r, 0) / wallets.length * 2 : 30;
  wallets.forEach((o, k) => {
    const was = prev?.get(o.n.id);
    if (was && Number.isFinite(was.x) && Number.isFinite(was.y)) {
      xs[o.i] = was.x;
      ys[o.i] = was.y;
      kept.add(o.i);
      return;
    }
    const a = k * 2.399963 + hash01(o.n.id) * 0.9;
    const rad = meanD * 0.62 * Math.sqrt(k);
    xs[o.i] = cx + Math.cos(a) * rad * (w / Math.max(w, h)) * 1.25;
    ys[o.i] = cy + Math.sin(a) * rad * (h / Math.max(w, h));
  });
  // Warm only when most wallets were placed before: a first draw (or a map
  // of mostly new wallets) needs the full schedule to spread.
  const warm = wallets.length > 0 && kept.size * 2 > wallets.length;
  // How far two wallets keep apart beyond touching: the cloud
  // spreads over the box instead of packing into its middle.
  const reach = Math.min(w, h) * 0.22;
  // The SPREADING forces: they shape a first layout. Re-run over a finished
  // one they drift every bubble a little each minute, so a WARM layout
  // (most wallets placed before) skips them: only what must move moves --
  // collisions and the box.
  const spread = (alpha: number) => {
    // Gravity, weaker across the wide axis so the cloud fills the box.
    const gx = 0.004 + 0.01 * alpha;
    const gy = 0.008 + 0.022 * alpha;
    for (let i = 0; i < nodes.length; i += 1) {
      xs[i] += (cx - xs[i]) * gx * (h / w);
      ys[i] += (cy - ys[i]) * gy;
    }
    // A soft push between wallets inside each other's reach.
    for (let i = 0; i < nodes.length; i += 1) {
      if (nodes[i].kind !== "wallet") continue;
      for (let j = i + 1; j < nodes.length; j += 1) {
        if (nodes[j].kind !== "wallet") continue;
        const dx = xs[j] - xs[i];
        const dy = ys[j] - ys[i];
        const d = Math.hypot(dx, dy) || 0.01;
        const gap = d - nodes[i].r - nodes[j].r;
        if (gap >= reach) continue;
        const k = (1 - Math.max(0, gap) / reach) * 0.9 * (0.35 + 0.65 * alpha) / d;
        xs[i] -= dx * k; ys[i] -= dy * k;
        xs[j] += dx * k; ys[j] += dy * k;
      }
    }
  };
  for (let pass = 0; pass < passes; pass += 1) {
    if (!warm) spread(1 - pass / passes);
    // Collisions: no two shapes overlap.
    for (let i = 0; i < nodes.length; i += 1) {
      for (let j = i + 1; j < nodes.length; j += 1) {
        const min = nodes[i].r + nodes[j].r + 5;
        let dx = xs[j] - xs[i];
        let dy = ys[j] - ys[i];
        let d = Math.hypot(dx, dy);
        if (d >= min) continue;
        if (d < 0.01) {
          // Two at one point: part them along a stable direction.
          const a = hash01(nodes[i].id + nodes[j].id) * Math.PI * 2;
          dx = Math.cos(a); dy = Math.sin(a); d = 1;
        }
        const push = (min - d) / d / 2;
        xs[i] -= dx * push; ys[i] -= dy * push;
        xs[j] += dx * push; ys[j] += dy * push;
      }
    }
    // The box.
    for (let i = 0; i < nodes.length; i += 1) {
      const r = nodes[i].r + 3;
      xs[i] = Math.min(w - r, Math.max(r, xs[i]));
      ys[i] = Math.min(h - r, Math.max(r, ys[i]));
    }
  }
  const out = new Map<string, Placed>();
  nodes.forEach((n, i) => out.set(n.id, { x: xs[i], y: ys[i] }));
  return out;
}
