// Draws all the still lines of a group as one object instead of hundreds: the same picture for much less work.
import * as THREE from "three";

export function mergeLines(group: THREE.Group) {
  const lines = group.children.filter((o): o is THREE.Line => o instanceof THREE.Line && !o.children.length);
  if (lines.length < 2) return;
  const points: number[] = [], colors: number[] = [];
  const p = new THREE.Vector3();
  for (const line of lines) {
    line.updateMatrix();
    const { color, opacity } = line.material as THREE.LineBasicMaterial;
    const from = line.geometry.getAttribute("position"), index = line.geometry.index;
    const count = index ? index.count : from.count;
    const add = (i: number) => {
      p.fromBufferAttribute(from, index ? index.getX(i) : i).applyMatrix4(line.matrix);
      points.push(p.x, p.y, p.z);
      colors.push(color.r, color.g, color.b, opacity);
    };
    const pairs = line instanceof THREE.LineSegments;         // else one connected line
    for (let i = 0; i + 1 < count; i += pairs ? 2 : 1) { add(i); add(i + 1); }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 4));
  const material = (lines[0].material as THREE.LineBasicMaterial).clone();
  material.color.set(0xffffff);
  material.opacity = 1;
  material.vertexColors = true;
  for (const line of lines) {
    group.remove(line);
    line.geometry.dispose();
    (line.material as THREE.Material).dispose();
  }
  group.add(new THREE.LineSegments(geometry, material));
}
