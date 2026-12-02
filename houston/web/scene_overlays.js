import * as THREE from 'three';

export function createSceneOverlays(scene, active, contextTexture) {
  let styles = {};
  let sources = new Map();
  let water;
  const originals = new WeakMap();

  function applyStyle(object, key) {
    const material = object.material;
    if (!material?.color) return;
    const rule = styles[key];
    if (!rule && !originals.has(material)) return;
    if (!originals.has(material)) {
      originals.set(material, {
        color:material.color.clone(), opacity:material.opacity,
        transparent:material.transparent, depthWrite:material.depthWrite,
        size:material.size,
      });
    }
    const initial = originals.get(material);
    const source = sources.get(key);
    if (rule && source && object.isPoints && contextTexture) {
      const symbol = rule.symbol || source.symbol ||
        (source.id === 'metro_stops' ? 'bus' : source.id === 'trees' ? 'tree' : 'circle');
      material.color.copy(initial.color);
      material.map = contextTexture(symbol, rule.color);
      material.map.userData.sharedSceneSymbol = true;
    } else {
      if (rule) material.color.set(rule.color);
      else material.color.copy(initial.color);
      if (object.isPoints && source && contextTexture) {
        const symbol = source.symbol || (source.id === 'metro_stops' ? 'bus' : source.id === 'trees' ? 'tree' : 'circle');
        material.map = contextTexture(symbol, source.color);
        material.map.userData.sharedSceneSymbol = true;
      }
    }
    material.opacity = rule?.opacity ?? initial.opacity;
    material.transparent = initial.transparent || material.opacity < 1;
    material.depthWrite = initial.depthWrite && material.opacity === 1;
    if (object.isPoints) {
      const radius = Number(document.getElementById('point-radius')?.value);
      const fallback = key === 'points' && Number.isFinite(radius) ? radius * 2 : initial.size;
      material.size = rule?.size ?? fallback;
    }
    material.needsUpdate = true;
  }

  function styleTile(group) {
    for (const layer of group.children) {
      layer.traverse(object => applyStyle(object, layer.name));
    }
  }

  function drawWater(surface) {
    if (water) {
      scene.remove(water);
      water.geometry.dispose();
      water.material.dispose();
      water = undefined;
    }
    if (!surface?.cells?.length) return;
    const {cells, cellWidth, cellHeight} = surface;
    const positions = new Float32Array(cells.length / 4 * 18);
    for (let source = 0, target = 0; source < cells.length; source += 4, target += 18) {
      const x = cells[source], y = cells[source + 1], height = cells[source + 2];
      const east = x + cellWidth, north = -y, south = north + cellHeight;
      positions.set([
        x,height,north, x,height,south, east,height,north,
        east,height,north, x,height,south, east,height,south,
      ], target);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    const material = new THREE.MeshBasicMaterial({
      color:0x137fc7, opacity:.65, transparent:true, depthWrite:false, side:THREE.DoubleSide,
      polygonOffset:true, polygonOffsetFactor:-1, polygonOffsetUnits:-1,
    });
    water = new THREE.Mesh(geometry, material);
    water.renderOrder = 2;
    applyStyle(water, 'water');
    scene.add(water);
  }

  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== window.parent) return;
    if (event.data?.type === 'scene-styles') {
      styles = event.data.styles;
      for (const group of active.values()) styleTile(group);
      if (water) applyStyle(water, 'water');
    }
    if (event.data?.type === 'scene-water') drawWater(event.data.surface);
  });
  return {
    styleTile,
    ready(manifest) {
      const layers = manifest.public_context?.layers || [];
      sources = new Map(layers.map(source => ['ctx_' + source.id, source]));
      window.parent.postMessage({type:'scene-options-ready', layers}, location.origin);
    },
  };
}
