// 動きの部品。すべて時刻 t（秒）から値を決める純粋関数。状態を持たない。
const K = (() => {
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const lerp = (a, b, u) => a + (b - a) * u;
  // a〜b 秒の区間での進み具合 0→1（区間外は 0 / 1 に張り付く）
  const seg = (t, a, b) => clamp((t - a) / (b - a));
  const E = {
    linear: (u) => u,
    inQuad: (u) => u * u, outQuad: (u) => 1 - (1 - u) * (1 - u),
    inOutQuad: (u) => (u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2),
    outCubic: (u) => 1 - Math.pow(1 - u, 3), inCubic: (u) => u * u * u,
    inOutCubic: (u) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2),
    outQuint: (u) => 1 - Math.pow(1 - u, 5),
    inOutQuint: (u) => (u < 0.5 ? 16 * u ** 5 : 1 - Math.pow(-2 * u + 2, 5) / 2),
    outExpo: (u) => (u === 1 ? 1 : 1 - Math.pow(2, -10 * u)),
    inOutExpo: (u) => (u === 0 ? 0 : u === 1 ? 1 : u < 0.5 ? Math.pow(2, 20 * u - 10) / 2 : (2 - Math.pow(2, -20 * u + 10)) / 2),
    outBack: (u, s = 1.70158) => 1 + (s + 1) * Math.pow(u - 1, 3) + s * Math.pow(u - 1, 2),
    outElastic: (u) => (u === 0 || u === 1 ? u : Math.pow(2, -10 * u) * Math.sin((u * 10 - 0.75) * (2 * Math.PI) / 3) + 1),
  };
  // ばね（行き過ぎて戻る）。k が大きいほど速く、d が大きいほど早く止まる
  const spring = (u, k = 9, d = 5) => (u <= 0 ? 0 : 1 - Math.exp(-d * u) * Math.cos(k * u));
  // シード固定の乱数（同じ seed なら毎回同じ値＝コマ間でチラつかない）
  const rand = (seed) => { let x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453; return x - Math.floor(x); };
  const noise1 = (x, seed = 0) => { const i = Math.floor(x), f = x - i, s = f * f * (3 - 2 * f); return lerp(rand(i + seed * 101), rand(i + 1 + seed * 101), s) * 2 - 1; };
  // 拍：bpm と t から「何拍目か」「拍の中の位置」
  const beat = (t, bpm, offset = 0) => { const b = (t - offset) * bpm / 60; return { n: Math.floor(b), f: b - Math.floor(b) }; };
  // コマ落とし（12fps 相当のカクカク感など）
  const stepTime = (t, fps) => Math.floor(t * fps) / fps;
  // 画像の読み込み（COMP.ready で待つ）
  const img = (src) => new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = () => rej(new Error("画像が読めません: " + src)); i.src = src; });
  // 連番画像（Blender の書き出しなど）を t に合わせて返す。pattern 例: "frames/%04d.png"
  const seqCache = new Map();
  const seqFrame = async (pattern, t, fps = 30, start = 1) => {
    const n = Math.round(t * fps) + start, src = pattern.replace(/%0(\d)d/, (_, w) => String(n).padStart(+w, "0"));
    if (!seqCache.has(src)) { if (seqCache.size > 8) seqCache.delete(seqCache.keys().next().value); seqCache.set(src, img(src)); }
    return seqCache.get(src);
  };
  // 文字：1行を中央揃えで描く（影つき）。canvas の ctx を渡す
  const text = (ctx, s, x, y, { font = "900 96px 'Noto Sans JP'", color = "#fff", align = "center", shadow = null, spacing = 0 } = {}) => {
    ctx.save(); ctx.font = font; ctx.fillStyle = color; ctx.textAlign = align; ctx.textBaseline = "middle";
    if ("letterSpacing" in ctx) ctx.letterSpacing = spacing + "px";
    if (shadow) { ctx.shadowColor = shadow.color || "rgba(0,0,0,.6)"; ctx.shadowBlur = shadow.blur ?? 16; ctx.shadowOffsetY = shadow.y ?? 4; }
    ctx.fillText(s, x, y); ctx.restore();
  };
  return { clamp, lerp, seg, E, spring, rand, noise1, beat, stepTime, img, seqFrame, text };
})();
