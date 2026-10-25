// One small stroke icon set, drawn inline.
//
// The sidebar used unicode glyphs (◆ ◇ ◎ ≡), which render at a different
// size, weight and baseline in every font -- three of them were the same
// diamond -- so the navigation read as a list of bullets rather than as a
// set of places. These are 24-unit paths stroked at the current colour, so
// an icon follows the text it sits beside (active, hover, muted) with no
// extra CSS. No icon library: thirty paths do not justify a dependency.

const PATHS: Record<string, string[]> = {
  home: ["M3 10.5 12 3l9 7.5", "M5 9.5V20h5v-6h4v6h5V9.5"],
  radar: ["M12 12 19 5", "M20.5 12A8.5 8.5 0 1 1 12 3.5", "M16.2 12A4.2 4.2 0 1 1 12 7.8",
          "M12 12h.01"],
  coins: ["M9 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z", "M15.5 9.6A6 6 0 1 1 9.6 15.5"],
  eye: ["M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"],
  bell: ["M6 16V11a6 6 0 1 1 12 0v5l2 2H4z", "M10 20a2 2 0 0 0 4 0"],
  volume: ["M4 9.5h3.5L12 5.5v13l-4.5-4H4z", "M15.5 9a4 4 0 0 1 0 6",
           "M18.3 6.3a8 8 0 0 1 0 11.4"],
  scan: ["M4 8V5a1 1 0 0 1 1-1h3", "M16 4h3a1 1 0 0 1 1 1v3", "M20 16v3a1 1 0 0 1-1 1h-3",
         "M8 20H5a1 1 0 0 1-1-1v-3", "M7 12h10"],
  compass: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "m15.5 8.5-2 5-5 2 2-5z"],
  wallet: ["M3 7a2 2 0 0 1 2-2h13v4", "M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2z",
           "M16 14.5h.01"],
  moon: ["M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"],
  sun: ["M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M12 2v2", "M12 20v2", "m4.9 4.9 1.4 1.4",
        "m17.7 17.7 1.4 1.4", "M2 12h2", "M20 12h2", "m4.9 19.1 1.4-1.4", "m17.7 6.3 1.4-1.4"],
  usercheck: ["M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M2 21a7 7 0 0 1 14 0", "m16 11 2 2 4-4"],
  binoculars: ["M6.5 20a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z",
               "M17.5 20a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z", "M10 16h4",
               "M3 16.5 5 6a2 2 0 0 1 4 0v8", "M21 16.5 19 6a2 2 0 0 0-4 0v8"],
  trophy: ["M8 4h8v5a4 4 0 0 1-8 0z", "M16 5h3v2a3 3 0 0 1-3 3", "M8 5H5v2a3 3 0 0 0 3 3",
           "M12 13v4", "M8 20h8", "M9.5 17h5v3h-5z"],
  columns: ["M4 4h6v16H4z", "M14 4h6v16h-6z"],
  sparkles: ["M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z",
             "M19 15l.7 1.8 1.8.7-1.8.7L19 20l-.7-1.8-1.8-.7 1.8-.7z"],
  chart: ["M4 20V4", "M4 20h16", "m7 15 4-5 3 3 5-7"],
  cpu: ["M7 7h10v10H7z", "M10 10h4v4h-4z", "M9 3v4", "M15 3v4", "M9 17v4", "M15 17v4",
        "M3 9h4", "M3 15h4", "M17 9h4", "M17 15h4"],
  pulse: ["M3 12h4l3-8 4 16 3-8h4"],
  heart: ["M12 20s-7-4.4-9-9a5 5 0 0 1 9-3 5 5 0 0 1 9 3c-2 4.6-9 9-9 9z"],
  plug: ["M9 3v5", "M15 3v5", "M6 8h12v3a6 6 0 0 1-12 0z", "M12 17v4"],
  layers: ["m12 3 9 5-9 5-9-5z", "m3 13 9 5 9-5"],
  database: ["M12 8c4.4 0 8-1.3 8-3s-3.6-3-8-3-8 1.3-8 3 3.6 3 8 3z", "M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5",
             "M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"],
  users: ["M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M2 21a7 7 0 0 1 14 0", "M16 3.5a4 4 0 0 1 0 7",
          "M22 21a7 7 0 0 0-4-6.3"],
  search: ["M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z", "m21 21-5-5"],
  refresh: ["M20 11a8 8 0 0 0-14.8-4", "M4 4v3.5h3.5", "M4 13a8 8 0 0 0 14.8 4", "M20 20v-3.5h-3.5"],
  pause: ["M8 5v14", "M16 5v14"],
  play: ["M7 4.5v15l12-7.5z"],
  back: ["M19 12H5", "m11 18-6-6 6-6"],
  menu: ["M4 6h16", "M4 12h16", "M4 18h16"],
  close: ["M6 6l12 12", "M18 6 6 18"],
  collapse: ["M4 4h16v16H4z", "M9 4v16", "m15 9-3 3 3 3"],
  expand: ["M4 4h16v16H4z", "M9 4v16", "m13 9 3 3-3 3"],
  logout: ["M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3", "M10 17l5-5-5-5", "M15 12H4"],
  pin: ["M9 4h6l-1 6 3 3H7l3-3z", "M12 13v7"],
  clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  bolt: ["M13 3 5 13h6l-1 8 8-10h-6z"],
  target: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
           "M12 12h.01"],
  external: ["M14 4h6v6", "M20 4 11 13", "M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"],
  filter: ["M4 5h16l-6 7v6l-4 2v-8z"],
  download: ["M12 4v11", "m7 10 5 5 5-5", "M5 20h14"],
  shield: ["M12 3 5 6v5c0 4.5 3 8.5 7 10 4-1.5 7-5.5 7-10V6z"],
  // Four that `nav.ts` has named since the learning layer shipped and this
  // map never had. `Icon` falls back to `target` for an unknown name, so
  // Learning, Model Lab, Case Lab, All Patterns and Anomalies were all
  // drawing a bullseye -- five pages with the wrong glyph and nothing that
  // failed, because `PATHS` is a `Record<string, string[]>` and therefore
  // `IconName` is `string`: the type could not catch it and the fallback
  // made it look deliberate.
  flask: ["M10 3h4", "M11 3v6l-5.5 9A1.5 1.5 0 0 0 6.8 20h10.4a1.5 1.5 0 0 0 1.3-2L13 9V3",
          "M8.5 14h7"],
  list: ["M8 6h13", "M8 12h13", "M8 18h13", "M3.5 6h.01", "M3.5 12h.01",
         "M3.5 18h.01"],
  alert: ["M12 3 2.5 20h19z", "M12 9v5", "M12 17.5h.01"],
  sliders: ["M4 7h10", "M18 7h2", "M4 17h4", "M12 17h8", "M16 4.5v5",
            "M10 14.5v5"],
  // The table jump buttons drew the text glyphs ◀ ▶ ▲ ▼, which render at a
  // different weight on every platform font and next to nothing else here.
  chevronLeft: ["m15 6-6 6 6 6"],
  chevronRight: ["m9 6 6 6-6 6"],
  chevronUp: ["m6 15 6-6 6 6"],
  chevronDown: ["m6 9 6 6 6-6"],
  more: ["M5 12h.01", "M12 12h.01", "M19 12h.01"],
  // The nickname button drew the text glyph ✎, which a phone's font drew
  // as a stray "·" beside the wallet's name (the wallet-pages QA, L4).
  pencil: ["M4 20h4L19 9l-4-4L4 16z", "m13.5 6.5 4 4"],
};

export type IconName = keyof typeof PATHS;

export function Icon({
  name,
  size = 16,
  className,
  title,
}: {
  name: IconName | string;
  size?: number;
  className?: string;
  title?: string;
}) {
  const d = PATHS[name] ?? PATHS.target;
  return (
    <svg
      className={`icon ${className ?? ""}`}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
    >
      {title && <title>{title}</title>}
      {d.map((p, i) => (
        <path key={i} d={p} />
      ))}
    </svg>
  );
}

/** The RayTrack mark: a beam crossing a target. */
export function RayMark({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="ray-mark">
      <defs>
        <linearGradient id="rt-beam" x1="0" y1="1" x2="1" y2="0">
          <stop offset="0" stopColor="#3d7bff" />
          <stop offset="1" stopColor="#2fe0c8" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="30" height="30" rx="9" fill="#0d1526" stroke="url(#rt-beam)" strokeWidth="1.5" />
      <circle cx="16" cy="16" r="7.5" fill="none" stroke="#2a3b5c" strokeWidth="1.5" />
      <circle cx="16" cy="16" r="3" fill="none" stroke="#2a3b5c" strokeWidth="1.5" />
      <path d="M6 26 L25 7" stroke="url(#rt-beam)" strokeWidth="2.6" strokeLinecap="round" />
      <circle cx="25" cy="7" r="2.4" fill="#2fe0c8" />
    </svg>
  );
}
