/* ===========================================================================
   BACKUP — Catbot's original "cylindrical" eyes (pre-FELINE-E7 redesign).
   Not loaded by anything. Kept verbatim so the old look can be restored if
   the sleek lens redesign doesn't work out.

   Why it was replaced: the iris, pupil and both highlights were flat
   CircleGeometry discs stacked at z = .105 / .11 / .115 in front of a
   z-squashed sphere. Dead-on it read fine, but from any other angle the
   tiers separated and the eye looked like a puck / cylinder glued to the
   face.

   ---------------------------------------------------------------- RESTORE
   In web/catbot3d.html:
   1. Replace the whole "eyes — FELINE-E7 optical sensors" block with
      section [2] below (and drop the capGeometry() helper + the
      setPupilAperture() function, which nothing else uses).
   2. Replace galaxyIrisTexture() with section [1] below.
   3. In applyLook(), swap the iris-recolor loop back to section [3] (and drop
      the lid-texture rebuild alongside it).
   4. In applyTransforms(), swap the pupil line back to section [4].
   5. In the animate loop, swap the lid block back to section [5] — the old
      eyes blinked by squashing the whole eye group, so there are no separate
      eyelid meshes to drive.
   The materials the old block relied on (darkEye) are still defined in
   catbot3d.html, so nothing else needs touching.
   ======================================================================== */

/* ------------------------------------------------------------------ [1]
   old iris texture: drawn for a flat CircleGeometry's planar UVs */
function galaxyIrisTexture(eyeHex) {
  const cv = document.createElement('canvas'); cv.width = cv.height = 256;
  const g = cv.getContext('2d');
  const c = col(eyeHex), deep = shade(eyeHex, .35), glow = shade(eyeHex, 1.55);
  const gr = g.createRadialGradient(128, 128, 10, 128, 128, 128);
  gr.addColorStop(0, `#${glow.getHexString()}`);
  gr.addColorStop(.45, `#${c.getHexString()}`);
  gr.addColorStop(.85, `#${deep.getHexString()}`);
  gr.addColorStop(1, '#12081f');
  g.fillStyle = gr; g.fillRect(0, 0, 256, 256);
  // nebula swirls
  for (let i = 0; i < 40; i++) {
    const a = Math.random() * 6.28, r = 30 + Math.random() * 85;
    g.fillStyle = `rgba(255,255,255,${.03 + Math.random() * .05})`;
    g.beginPath();
    g.ellipse(128 + Math.cos(a) * r, 128 + Math.sin(a) * r,
              14 + Math.random() * 22, 5 + Math.random() * 8, a, 0, 7);
    g.fill();
  }
  // stars
  for (let i = 0; i < 90; i++) {
    const a = Math.random() * 6.28, r = 18 + Math.random() * 100;
    g.fillStyle = `rgba(255,255,255,${.4 + Math.random() * .6})`;
    const s = .6 + Math.random() * 1.6;
    g.fillRect(128 + Math.cos(a) * r, 128 + Math.sin(a) * r, s, s);
  }
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/* ------------------------------------------------------------------ [2]
   old eye build — went straight into head, right after the pusheen stripes */
/* eyes — galaxy optical sensors */
const eyes = [], pupils = [];
let irisTex = galaxyIrisTexture(LOOK.eye);
for (const sx of [-1, 1]) {
  const eye = new THREE.Group();
  eye.position.set(sx * .285, .03, .62);       // proud of the face fur
  const ball = new THREE.Mesh(new THREE.SphereGeometry(.225, 28, 20), darkEye);
  ball.scale.z = .52;
  eye.add(ball);
  const iris = new THREE.Mesh(new THREE.CircleGeometry(.205, 32),
    new THREE.MeshStandardMaterial({ map: irisTex, emissive: '#6633aa',
      emissiveMap: irisTex, emissiveIntensity: .7, roughness: .25 }));
  iris.position.z = .105;
  eye.add(iris);
  const pupil = new THREE.Mesh(new THREE.CircleGeometry(.088, 24),
    new THREE.MeshBasicMaterial({ color: '#0d0714' }));
  pupil.position.z = .11;
  eye.add(pupil);
  pupils.push(pupil);
  const hi = new THREE.Mesh(new THREE.CircleGeometry(.055, 16),
    new THREE.MeshBasicMaterial({ color: '#ffffff' }));
  hi.position.set(-.07, .08, .115);
  eye.add(hi);
  const hi2 = new THREE.Mesh(new THREE.CircleGeometry(.024, 12),
    new THREE.MeshBasicMaterial({ color: '#d8ffe9' }));
  hi2.position.set(.06, -.06, .115);
  eye.add(hi2);
  eyes.push(eye); head.add(eye);
}

/* ------------------------------------------------------------------ [3]
   old applyLook() iris recolor — depended on the iris being children[1] */
irisTex = galaxyIrisTexture(LOOK.eye);
eyes.forEach(eye => {
  const iris = eye.children[1];
  iris.material.map = irisTex; iris.material.emissiveMap = irisTex;
  iris.material.needsUpdate = true;
});

/* ------------------------------------------------------------------ [4]
   old applyTransforms() pupil line — a flat disc could just be scaled */
pupils.forEach(p => p.scale.setScalar(clamp(LOOK.pupil, .4, 1.8)));

/* ------------------------------------------------------------------ [5]
   old animate() blink — squashed the eye group itself. This is why the lid
   looked like it closed from a different direction on every extreme gaze:
   scale.y ran inside the group that the gaze rotation had already turned. */
eyes.forEach(eye => {
  eye.scale.y = Math.max(.06, lid);
  eye.rotation.y = sleeping ? 0 : trackX * .25;
  eye.rotation.x = sleeping ? 0 : -trackY * .15;
});
