export function createTheme({ THREE, scene, ground, block, E, seg, lerp, screenPoint }) {
  const kitchen = new THREE.Group();
  kitchen.position.set(-23, ground, -22);
  scene.add(kitchen);
  block(kitchen, '#d5e7db', 70, 3.5, 37, 0, 1.75, 0);
  block(kitchen, '#c0d9cc', 68, 27, 2.2, 0, 15, -17);
  block(kitchen, '#bcd8ce', 2.2, 24, 36, -33, 14, 0);
  for (const x of [-13, 4, 21]) {
    block(kitchen, '#cedbd9', 14, 13, 12, x, 9.5, -5);
    block(kitchen, '#ecf4f0', 15, 2, 13.2, x, 17, -5);
    block(kitchen, '#799f96', 8, 1.1, 1.0, x, 12, 1.8);
  }
  block(kitchen, '#d1e1e2', 12, 21, 12, -24, 14, -5);
  block(kitchen, '#5b8a80', 1.3, 6, 1, -21.5, 16, 1.5);
  function cylinder(group, top, bottom, h, tint, x, y, z) {
    const model = new THREE.Mesh(new THREE.CylinderGeometry(top, bottom, h, 24),
      new THREE.MeshLambertMaterial({ color: tint }));
    model.position.set(x,y,z);
    group.add(model);
    return model;
  }
  cylinder(kitchen, 5, 4.2, 5.4, '#468c80', -13, 20, -5);
  cylinder(kitchen, 5.3, 5.3, 1.1, '#37786d', -13, 23, -5);
  cylinder(kitchen, 1.1, 1.3, 1.2, '#34695f', -13, 24, -5);

  const tray = new THREE.Group();
  scene.add(tray);
  block(tray, '#2f8c81', 52, 2.2, 26, 0, 1.1, 0);
  block(tray, '#acdcd0', 48, .55, 22, 0, 2.42, 0);
  for (const [x,tint] of [[-14,'#fff3dc'],[3,'#f6e7cb']]) cylinder(tray,7,6,1.9,tint,x,3.0,0);
  const milk = new THREE.Group();
  milk.position.set(15.8, 7, 1);
  tray.add(milk);
  block(milk, '#f4f8fe', 6.0, 8.4, 6.3, 0, 0, 0);
  block(milk, '#67a0c3', 6.1, 2.8, 6.4, 0, -.8, 0);
  const parts = [
    cylinder(tray, 5.1, 5.6, 2.6, '#fffbf0', -14, 6, 0),
    cylinder(tray, 5.2, 4.6, 2.3, '#e7a056', 3, 6, 0),
    milk,
  ];
  const timings = [2.77,3.26,3.72];
  function updateTheme(t) {
    const open = E.outCubic(seg(t,1.82,2.45));
    const serve = E.inOutCubic(seg(t,2.3,4.62));
    kitchen.visible = open > 0;
    kitchen.scale.y = Math.max(.001,open);
    tray.visible = t > 2.13;
    tray.position.set(lerp(-4, 23, serve), ground, lerp(12, 32, serve));
    tray.scale.setScalar(Math.max(.001,E.outBack(seg(t,2.13,2.53))));
    for (const [i,food] of parts.entries()) {
      const first = timings[i];
      const placed = E.outCubic(seg(t, first, first+.47));
      food.visible = t > first;
      food.position.y = (i===2 ? 6.95 : 5.12) + 21 * (1-placed);
      food.scale.setScalar(Math.max(.001,E.outCubic(seg(t,first,first+.18))));
    }
  }
  return t => {
    updateTheme(t);
    const labels = [];
    if (t > 2.19) labels.push(["給食室", screenPoint(-23, 38, -26)]);
    if (t > 2.59) labels.push(["お昼ごはん", screenPoint(tray.position.x, ground, tray.position.z + 16)]);
    return labels;
  };
}
