/* HeartWings · sRGB hex in, rounded sRGB hex out. No DOM or network required. */
function workspacePalette(primary) {
  const raw = primary.trim().replace(/^#/, "");
  if (!/^(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(raw)) throw new Error("HEX 색상 3자리 또는 6자리를 입력하세요.");
  const P = "#" + (raw.length === 3 ? [...raw].map(x => x + x).join("") : raw).toUpperCase();
  const rgb = hex => hex.slice(1).match(/../g).map(x => parseInt(x, 16));
  const hex = channels => "#" + channels.map(v => Math.round(v).toString(16).padStart(2, "0")).join("").toUpperCase();
  const [r, g, b] = rgb(P);
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  const h = !d ? 0 : (360 + 60 * (max === r ? (g - b) / d : max === g ? 2 + (b - r) / d : 4 + (r - g) / d)) % 360;
  const k = Math.min(1, d / 99); // max(R,G,B) - min(R,G,B) for #076A62 = 99
  function tone(offset, saturation, lightness) {
    const H = (h + offset + 360) % 360, L = lightness / 100;
    const a = (saturation * k / 100) * Math.min(L, 1 - L);
    return hex([0, 8, 4].map(n => {
      const t = (n + H / 30) % 12;
      return 255 * (L - a * Math.max(-1, Math.min(t - 3, 9 - t, 1)));
    }));
  }
  const coefficients = {
    "ink": [20.85, 38.46, 15.29],
    "secondary": [23.71, 21.47, 31.96],
    "muted": [22.85, 15.63, 37.65],
    "primary-deep": [-1.23, 84.95, 18.24],
    "selected": [-8.01, 46.67, 88.24],
    "pale": [-10.15, 40, 94.12],
    "window": [4.85, 23.81, 95.88],
    "surface": [0, 0, 100],
    "divider": [4.85, 18.64, 88.43],
    "control-outline": [13.74, 11.3, 53.14],
    "field-outline": [14.85, 14.81, 68.24],
    "dark-ink": [-6.06, 40.74, 94.71],
    "dark-secondary": [8.38, 21.52, 84.51],
    "dark-muted": [14.08, 19.7, 74.12],
    "dark-primary": [-8.41, 62.09, 70],
    "dark-primary-deep": [-15.43, 59.66, 76.67],
    "dark-selected": [-3.23, 42.62, 23.92],
    "dark-window": [21.21, 44, 9.8],
    "dark-surface": [19.25, 35.21, 13.92],
    "dark-pale": [-4, 33, 18],
    "dark-divider": [15, 20, 28],
    "dark-control-outline": [14, 13, 58],
    "dark-field-outline": [15, 16, 37]
  };
  const colors = {primary: P};
  for (const [name, triple] of Object.entries(coefficients)) colors[name] = tone(...triple);
  function luminance(color) {
    const linear = rgb(color).map(v => v / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
    return linear[0] * .2126 + linear[1] * .7152 + linear[2] * .0722;
  }
  function contrast(a, b) {
    const x = luminance(a), y = luminance(b);
    return (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
  }
  function guard(color, backgrounds, minimum, dark) {
    const start = rgb(color), target = dark ? 255 : 0;
    for (let step = 0; step <= 100; step++) {
      const candidate = hex(start.map(c => c + (target - c) * step / 100));
      if (backgrounds.every(bg => contrast(candidate, bg) >= minimum)) return candidate;
    }
    throw new Error("대비를 맞출 수 없습니다.");
  }
  // Keep the existing info, caution, destructive and group text legible on a selected row.
  colors.selected = guard(colors.selected, ["#245FAC", "#925306", "#AD303C", "#6646A7"], 4.5, true);
  for (const dark of [false, true]) {
    const prefix = dark ? "dark-" : "";
    const base = [colors[prefix + "window"], colors[prefix + "surface"]];
    const backgrounds = [...base, colors[prefix + "pale"], colors[prefix + "selected"]];
    for (const role of ["ink", "secondary", "muted", "primary-deep"]) {
      colors[prefix + role] = guard(colors[prefix + role], backgrounds, 4.5, dark);
    }
    const accent = dark ? "dark-primary" : "accent";
    colors[accent] = guard(dark ? colors[accent] : P, backgrounds, 4.5, dark);
    colors[prefix + "primary-edge"] = backgrounds.every(bg => contrast(P, bg) >= 3) ? P : colors[accent];
    colors[prefix + "control-outline"] = guard(colors[prefix + "control-outline"], base, 3, dark);
  }
  return colors;
}

function applyWorkspaceTheme(primary, onPrimary) {
  const root = document.documentElement.style;
  root.setProperty("--hw-on-primary", onPrimary);
  for (const [name, value] of Object.entries(workspacePalette(primary))) {
    root.setProperty("--hw-" + name, value);
  }
}
