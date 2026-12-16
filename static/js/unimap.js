// University map for the professor directory. Offline: built-in coordinates and local Natural Earth outlines
// (worldmap.js, loaded on first use). Google Maps is only an outbound link opened by the user.
const NS = 'http://www.w3.org/2000/svg';
function svg(name, attrs = {}, text = null) {
  const el = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text != null) el.textContent = text;
  return el;
}

// [latitude, longitude, full name, ...aliases]. Aliases are compared after key(); the directory's university
// column is matched after people.js institution() (parentheses removed, "_" → space).
const PLACES = [
  [37.4275, -122.1697, 'Stanford University', 'Stanford'],
  [37.8719, -122.2585, 'UC Berkeley', 'Berkeley', 'University of California Berkeley'],
  [32.8801, -117.2340, 'UC San Diego', 'UCSD'],
  [34.0689, -118.4452, 'UCLA'],
  [34.0224, -118.2851, 'University of Southern California', 'USC'],
  [34.1377, -118.1253, 'Caltech', 'California Institute of Technology'],
  [34.4140, -119.8489, 'UC Santa Barbara', 'UCSB'],
  [38.5382, -121.7617, 'UC Davis'],
  [33.6405, -117.8443, 'UC Irvine', 'UCI'],
  [47.6553, -122.3035, 'University of Washington', 'UW', 'Washington', 'UW Seattle'],
  [49.2606, -123.2460, 'University of British Columbia', 'UBC'],
  [33.4242, -111.9281, 'Arizona State University', 'Arizona State', 'ASU'],
  [40.7649, -111.8421, 'University of Utah', 'Utah'],
  [40.0076, -105.2659, 'University of Colorado Boulder', 'CU Boulder', 'Colorado'],
  [30.2849, -97.7341, 'UT Austin', 'University of Texas at Austin', 'Texas'],
  [30.6187, -96.3365, 'Texas A&M University', 'Texas A&M', 'TAMU'],
  [29.7174, -95.4018, 'Rice University', 'Rice'],
  [44.9740, -93.2277, 'University of Minnesota', 'Minnesota', 'UMN'],
  [43.0766, -89.4125, 'University of Wisconsin–Madison', 'Wisconsin', 'UW Madison'],
  [40.1020, -88.2272, 'UIUC', 'University of Illinois Urbana-Champaign', 'Illinois'],
  [42.0565, -87.6753, 'Northwestern University', 'Northwestern'],
  [41.7886, -87.5987, 'University of Chicago', 'UChicago', 'Chicago'],
  [40.4237, -86.9212, 'Purdue University', 'Purdue'],
  [42.2780, -83.7382, 'University of Michigan', 'Michigan', 'UMich'],
  [40.0067, -83.0305, 'Ohio State University', 'Ohio State', 'OSU'],
  [43.6629, -79.3957, 'University of Toronto', 'Toronto', 'UofT'],
  [43.4723, -80.5449, 'University of Waterloo', 'Waterloo'],
  [45.5048, -73.5772, 'McGill University', 'McGill'],
  [40.4433, -79.9436, 'Carnegie Mellon University', 'CMU', 'Carnegie Mellon'],
  [40.7982, -77.8599, 'Penn State University', 'Penn State', 'PSU'],
  [39.9522, -75.1932, 'University of Pennsylvania', 'Pennsylvania', 'UPenn', 'Penn'],
  [40.3431, -74.6551, 'Princeton University', 'Princeton'],
  [40.8075, -73.9626, 'Columbia University', 'Columbia'],
  [40.7295, -73.9965, 'New York University', 'NYU'],
  [42.4534, -76.4735, 'Cornell University', 'Cornell'],
  [41.3163, -72.9223, 'Yale University', 'Yale'],
  [41.8268, -71.4025, 'Brown University', 'Brown'],
  [42.3601, -71.0942, 'MIT', 'Massachusetts Institute of Technology'],
  [42.3770, -71.1167, 'Harvard University', 'Harvard'],
  [42.3868, -72.5301, 'UMass Amherst', 'UMass'],
  [39.3299, -76.6205, 'Johns Hopkins University', 'Johns Hopkins', 'JHU'],
  [38.9869, -76.9426, 'University of Maryland', 'Maryland', 'UMD'],
  [38.0336, -78.5080, 'University of Virginia', 'Virginia', 'UVA'],
  [37.2284, -80.4234, 'Virginia Tech'],
  [36.0014, -78.9382, 'Duke University', 'Duke'],
  [35.7847, -78.6821, 'NC State University', 'NC State'],
  [33.7756, -84.3963, 'Georgia Tech', 'Georgia Institute of Technology', 'GaTech'],
  [47.3763, 8.5477, 'ETH Zurich', 'ETH', 'ETHZ'],
  [46.5191, 6.5668, 'EPFL'],
  [50.8777, 4.7004, 'KU Leuven', 'Leuven'],
  [52.0022, 4.3736, 'TU Delft', 'Delft'],
  [48.1497, 11.5679, 'TU Munich', 'TUM', 'Technical University of Munich'],
  [52.2043, 0.1149, 'University of Cambridge', 'Cambridge'],
  [51.7548, -1.2544, 'University of Oxford', 'Oxford'],
  [51.4988, -0.1749, 'Imperial College London', 'Imperial'],
  [36.3721, 127.3604, 'KAIST'],
  [37.4599, 126.9519, 'Seoul National University', 'SNU', 'Seoul National'],
  [36.0136, 129.3214, 'POSTECH'],
  [40.0000, 116.3264, 'Tsinghua University', 'Tsinghua'],
  [39.9869, 116.3059, 'Peking University', 'Peking', 'PKU'],
  [1.2966, 103.7764, 'National University of Singapore', 'NUS'],
  [1.3483, 103.6831, 'Nanyang Technological University', 'NTU'],
  [35.7126, 139.7620, '東京大学', 'University of Tokyo', 'UTokyo', '東大'],
  [35.6051, 139.6836, '東京科学大学', 'Institute of Science Tokyo', 'Tokyo Tech', '東京工業大学', '東工大'],
  [35.6485, 139.7425, '慶應義塾大学', 'Keio', 'Keio University', '慶應'],
  [35.7094, 139.7197, '早稲田大学', 'Waseda', 'Waseda University', '早稲田'],
  [35.0262, 135.7808, '京都大学', 'Kyoto University', 'Kyoto', '京大'],
  [34.8222, 135.5244, '大阪大学', 'Osaka University', 'Osaka', '阪大'],
  [35.1545, 136.9640, '名古屋大学', 'Nagoya University', 'Nagoya', '名大'],
  [38.2547, 140.8397, '東北大学', 'Tohoku University', 'Tohoku'],
  [33.5966, 130.2172, '九州大学', 'Kyushu University', 'Kyushu', '九大'],
  [43.0770, 141.3410, '北海道大学', 'Hokkaido University', 'Hokkaido', '北大'],
];
const key = s => String(s || '').normalize('NFKC').toLowerCase().replace(/[^0-9a-z぀-ヿ一-鿿]+/g, '');
const INDEX = new Map(PLACES.flatMap(([lat, lon, full, ...aliases]) => [full, ...aliases].map(a => [key(a), { lat, lon, full }])));
export const locate = name => INDEX.get(key(name)) || null;
export const mapsLink = name => 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(locate(name)?.full || name);

export const REGIONS = [
  ['na', '北米', [-127, -65, 24, 52]],
  ['eu', 'ヨーロッパ', [-11, 31, 36, 60]],
  ['ea', '東アジア', [98, 147, 18, 47]],
  ['world', '世界', [-170, 180, -50, 75]],
];
const inside = (p, [w, e, s, n]) => p.lon >= w && p.lon <= e && p.lat >= s && p.lat <= n;
// The region holding the most universities (ties keep the list order); the world view only when nothing is placed.
export function bestRegion(places) {
  const [id, count] = REGIONS.slice(0, -1).map(([id, , box]) => [id, places.filter(p => inside(p, box)).length]).sort((a, b) => b[1] - a[1])[0];
  return count ? id : 'world';
}

let outlines;
// groups: [{ name, count, place }] (place from locate). Returns the <svg>; outlines load once, on first draw.
export async function drawMap(groups, region, selected, onSelect) {
  outlines ||= import('./worldmap.js');
  const { COUNTRIES, US_STATES } = await outlines;
  const [w, e, s, n] = (REGIONS.find(r => r[0] === region) || REGIONS[0])[2];
  const k = Math.cos((s + n) / 2 * Math.PI / 180), W = 1000, scale = W / ((e - w) * k), H = Math.round((n - s) * scale);
  const x = lon => ((lon - w) * k * scale).toFixed(1), y = lat => ((n - lat) * scale).toFixed(1);
  const path = rings => rings.map(r => {
    let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
    for (let i = 0; i < r.length; i += 2) { minLon = Math.min(minLon, r[i]); maxLon = Math.max(maxLon, r[i]); minLat = Math.min(minLat, r[i + 1]); maxLat = Math.max(maxLat, r[i + 1]); }
    if (maxLon / 10 < w - 5 || minLon / 10 > e + 5 || maxLat / 10 < s - 5 || minLat / 10 > n + 5) return '';
    let d = '';
    for (let i = 0; i < r.length; i += 2) d += (i ? 'L' : 'M') + x(r[i] / 10) + ' ' + y(r[i + 1] / 10);
    return d + 'Z';
  }).join('');
  const root = svg('svg', { class: 'umap-svg', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': '大学の位置' });
  root.append(svg('rect', { class: 'umap-sea', width: W, height: H }), svg('path', { class: 'umap-land', d: path(COUNTRIES) }));
  if (region === 'na' || region === 'world') root.append(svg('path', { class: 'umap-states', d: path(US_STATES) }));
  // every point is placed before any label, so a label never covers another university's dot;
  // larger universities first so they win label space, and labels that fit nowhere fall back to the tooltip
  const points = groups.filter(g => inside(g.place, [w, e, s, n])).sort((a, b) => b.count - a.count)
    .map(g => ({ g, cx: +x(g.place.lon), cy: +y(g.place.lat), r: 5 + 2.4 * Math.sqrt(g.count) }));
  const overlaps = (a, b) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];
  // Universities a few kilometres apart (MIT/Harvard, Berkeley/Stanford) would hide each other and the top dot
  // would swallow every click, so overlapping dots are nudged apart; the shift stays tiny at map scale.
  for (let pass = 0; pass < 60; pass++) {
    let moved = false;
    for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) {
      const a = points[i], b = points[j], min = a.r + b.r + 2;
      let dx = b.cx - a.cx, dy = b.cy - a.cy, d = Math.hypot(dx, dy);
      if (d >= min) continue;
      if (d < 0.01) { dx = 1; dy = 0; d = 1; }
      const push = (min - d) / (2 * d);
      a.cx -= dx * push; a.cy -= dy * push; b.cx += dx * push; b.cy += dy * push;
      moved = true;
    }
    if (!moved) break;
  }
  // getBBox reports glyph extents only while the <svg> is in the document, so labels are measured inside an
  // offscreen host that is removed again before the map is handed back
  const host = document.createElement('div');
  // a zero-size host makes Chrome skip text layout and return empty boxes, so the host needs a real size
  host.style.cssText = 'position:absolute;left:-9999px;top:0;width:1200px;height:800px;overflow:hidden;opacity:0;pointer-events:none';
  host.append(root);
  document.body.append(host);
  try {
    const circles = points.map(p => [p.cx - p.r, p.cy - p.r, p.cx + p.r, p.cy + p.r]), taken = [];
    for (const [i, { g, cx, cy, r }] of points.entries()) {
      const label = `${g.name} ${g.count}`;
      const dot = svg('g', { class: 'umap-dot' + (g.name === selected ? ' selected' : ''), tabindex: 0, role: 'button', 'aria-pressed': String(g.name === selected), 'aria-label': `${g.name}（${g.count}人）で絞り込む` });
      dot.append(svg('title', {}, `${g.place.full}（${g.count}人）`), svg('circle', { cx, cy, r }));
      root.append(dot);
      const dg = r * 0.7072;
      for (const [lx, ly, anchor] of [[cx + r + 3, cy + 5, 'start'], [cx - r - 3, cy + 5, 'end'], [cx, cy - r - 6, 'middle'], [cx, cy + r + 17, 'middle'],
        [cx + dg + 2, cy - dg - 4, 'start'], [cx + dg + 2, cy + dg + 13, 'start'], [cx - dg - 2, cy - dg - 4, 'end'], [cx - dg - 2, cy + dg + 13, 'end']]) {
        const text = svg('text', { x: lx, y: ly, 'text-anchor': anchor }, label);
        dot.append(text);
        const b = text.getBBox(), box = [b.x - 1.5, b.y - 1.5, b.x + b.width + 1.5, b.y + b.height + 1.5];
        // a label may touch its own dot but not any other dot or an already placed label
        if (box[0] < 0 || box[2] > W || box[1] < 0 || box[3] > H || taken.some(t => overlaps(t, box)) || circles.some((c, j) => j !== i && overlaps(c, box))) { text.remove(); continue; }
        taken.push(box); break;
      }
      dot.addEventListener('click', () => onSelect(g.name));
      dot.addEventListener('keydown', ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); onSelect(g.name); } });
    }
  } finally { host.remove(); }
  return root;
}
