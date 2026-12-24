// The orb's drifting code words, drawn all at once from one sheet of words. The original made a picture and a
// sprite for each of its 1700 words; this looks the same (same sizes, colours and drift) for far less work.
import * as THREE from "three";

const W = 256, H = 32;                                     // one word on the sheet

function sheetOf(words: string[]) {
  const c = document.createElement("canvas");
  c.width = W;
  c.height = H * words.length;
  const ctx = c.getContext("2d")!;
  ctx.font = "bold 14px Courier New";
  ctx.fillStyle = "#fff";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  words.forEach((word, i) => ctx.fillText(word, W / 2, H * (i + 0.5)));
  const sheet = new THREE.CanvasTexture(c);
  sheet.minFilter = THREE.LinearFilter;
  sheet.generateMipmaps = false;
  return sheet;
}

const vertexShader = `
  attribute vec4 place;                                    // phi, theta, radius, drift speed
  attribute vec4 tint;
  attribute vec2 word;                                     // row on the sheet, size
  uniform float turn, rows;
  varying vec2 vUv;
  varying vec4 vTint;
  void main() {
    float theta = place.y + place.w * turn;
    vec3 at = place.z * vec3(sin(place.x) * cos(theta), cos(place.x), sin(place.x) * sin(theta));
    vec4 seen = modelViewMatrix * vec4(at, 1.0);
    seen.xy += position.xy * word.y * vec2(5.0, 0.7);      // always faces you
    gl_Position = projectionMatrix * seen;
    vUv = vec2(uv.x, 1.0 - (word.x + 1.0 - uv.y) / rows);
    vTint = tint;
  }`;
const fragmentShader = `
  uniform sampler2D sheet;
  varying vec2 vUv;
  varying vec4 vTint;
  void main() { gl_FragColor = vec4(vTint.rgb, vTint.a * texture2D(sheet, vUv).a); }`;

export class TextCloud extends THREE.Mesh<THREE.InstancedBufferGeometry, THREE.ShaderMaterial> {
  constructor(words: string[], count: number, sizeFn: () => number, rFn: () => number, speedScale: [number, number]) {
    const place: number[] = [], tint: number[] = [], word: number[] = [];
    for (let i = 0; i < count; i++) {
      const alpha = 0.35 + Math.random() * 0.55;
      tint.push(1, (130 + Math.random() * 80) / 255, (20 + Math.random() * 30) / 255, alpha);
      word.push(Math.floor(Math.random() * words.length), sizeFn());
      place.push(Math.acos(2 * Math.random() - 1), Math.random() * Math.PI * 2, rFn(),
        (speedScale[0] + Math.random() * speedScale[1]) * (Math.random() > 0.5 ? 1 : -1));
    }
    const plane = new THREE.PlaneGeometry(1, 1);
    const geometry = new THREE.InstancedBufferGeometry();
    geometry.index = plane.index;
    geometry.setAttribute("position", plane.getAttribute("position"));
    geometry.setAttribute("uv", plane.getAttribute("uv"));
    geometry.setAttribute("place", new THREE.InstancedBufferAttribute(new Float32Array(place), 4));
    geometry.setAttribute("tint", new THREE.InstancedBufferAttribute(new Float32Array(tint), 4));
    geometry.setAttribute("word", new THREE.InstancedBufferAttribute(new Float32Array(word), 2));
    geometry.instanceCount = count;
    super(geometry, new THREE.ShaderMaterial({
      uniforms: { sheet: { value: sheetOf(words) }, turn: { value: 0 }, rows: { value: words.length } },
      vertexShader, fragmentShader, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
    }));
    this.frustumCulled = false;
  }

  drift(amount: number) {
    this.material.uniforms.turn.value += amount;
  }
}
