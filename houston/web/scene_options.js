(() => {
  const byId = id => document.getElementById(id);
  const scene = byId('scene');
  const bridge = (type, data) => scene.contentWindow?.postMessage({type, ...data}, location.origin);
  function load(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch {}
  }
  function download(name, data) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:'application/json'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function responseJson(url, options) {
    const response = await fetch(url, options);
    const result = await response.json();
    if (!response.ok) {
      const error = Error(result.error || 'HTTP ' + response.status);
      error.status = response.status;
      throw error;
    }
    return result;
  }

  const dashboard = byId('flood-panel');
  const showDashboard = byId('show-flood-panel');
  if (dashboard) {
    showDashboard.checked = load('hgac-visible-flood-dashboard', true);
    const apply = () => {
      dashboard.hidden = !showDashboard.checked;
      if (dashboard.hidden) byId('unload-flood')?.click();
    };
    showDashboard.onchange = () => {
      save('hgac-visible-flood-dashboard', showDashboard.checked);
      apply();
    };
    apply();
  } else {
    showDashboard.closest('label').hidden = true;
  }

  const symbols = ['circle', 'bus', 'tree', 'rail', 'water', 'park', 'building'];
  const coreLayers = [
    ['terrain', 'Terrain / aerial imagery', '#ffffff'],
    ['buildings', 'Buildings', '#c1cbd0'],
    ['roads', 'Road surfaces', '#384750'],
    ['sidewalks', 'Sidewalk surfaces', '#e0d8c9'],
    ['canopy', 'Canopy samples', '#3b8454'],
    ['points', 'LiDAR points', '#ffffff', 2],
    ['water', 'Simulated water', '#137fc7'],
  ];
  const isColor = x => typeof x === 'string' && /^#[\da-f]{6}$/i.test(x);
  function validate(doc) {
    if (doc?.version !== 1 || !doc.layers || Array.isArray(doc.layers) ||
        typeof doc.layers !== 'object' || Object.keys(doc.layers).length > 128) {
      throw Error('Choose a version 1 layer-style JSON file.');
    }
    const output = Object.create(null);
    for (const [id, rule] of Object.entries(doc.layers)) {
      if (!/^[a-z][a-z0-9_-]{0,79}$/.test(id) || !rule || Array.isArray(rule) ||
          typeof rule !== 'object') throw Error('Invalid layer style.');
      const {color, opacity, size, symbol} = rule;
      if (!isColor(color) || !Number.isFinite(opacity) || opacity < 0 || opacity > 1 ||
          (size !== undefined && (!Number.isFinite(size) || size < 1 || size > 64)) ||
          (symbol !== undefined && !symbols.includes(symbol))) throw Error('Invalid style for ' + id);
      output[id] = {color, opacity, size, symbol};
    }
    return output;
  }
  let styles;
  try { styles = validate(load('hgac-scene-styles-v1', {version:1, layers:{}})); }
  catch { styles = Object.create(null); }
  let layers = coreLayers;
  let mapLayerStyles = [];
  const layerList = byId('scene-style-layer');
  const styleColor = byId('scene-style-color');
  const styleOpacity = byId('scene-style-opacity');
  const styleSize = byId('scene-style-size');
  const styleSymbol = byId('scene-style-symbol');
  const styleStatus = byId('scene-style-status');

  function styleForm() {
    const layer = layers.find(([id]) => id === layerList.value);
    if (!layer) return;
    const [id, , color, size, symbol] = layer;
    const rule = styles[id];
    styleColor.value = rule?.color || color;
    styleOpacity.value = Math.round((rule?.opacity ?? (id === 'water' ? .65 : 1)) * 100);
    styleSize.value = rule?.size ?? size ?? 12;
    styleSize.closest('label').hidden = size == null;
    styleSymbol.value = rule?.symbol || symbol || 'circle';
    styleSymbol.closest('label').hidden = !symbol;
  }
  function loadLayerList() {
    const previous = layerList.value;
    layerList.replaceChildren(...layers.map(([id, name]) => new Option(name, id)));
    layerList.value = layers.some(([id]) => id === previous) ? previous : 'buildings';
    styleForm();
  }
  function applyMapStyles() {
    for (const {layer, source, icon} of mapLayerStyles) {
      const rule = styles['ctx_' + source.id];
      layer.eachLayer(item => {
        if (item.setStyle) item.setStyle({color:rule?.color || source.color, opacity:rule?.opacity ?? 1,
          fillOpacity:rule ? rule.opacity * .25 : .04});
        if (item.setIcon) {
          const scaledIcon = icon({...source, color:rule?.color || source.color, sceneSymbol:rule?.symbol});
          if (rule?.size != null) {
            const px = rule.size;
            scaledIcon.options.iconSize = [px, px];
            scaledIcon.options.iconAnchor = [px / 2, px / 2];
            const element = scaledIcon.options.html;
            element.style.width = element.style.height = px + 'px';
            element.querySelector('svg')?.setAttribute('width', Math.max(1, px - 4));
            element.querySelector('svg')?.setAttribute('height', Math.max(1, px - 4));
          }
          item.setIcon(scaledIcon);
          item.setOpacity(rule?.opacity ?? 1);
        }
      });
    }
  }
  function commitStyles(message) {
    save('hgac-scene-styles-v1', {version:1, layers:styles});
    bridge('scene-styles', {styles});
    applyMapStyles();
    styleStatus.textContent = message;
  }
  layerList.onchange = styleForm;
  byId('apply-scene-style').onclick = () => {
    if (!styleOpacity.reportValidity() || (!styleSize.closest('label').hidden && !styleSize.reportValidity())) return;
    const rule = {color:styleColor.value, opacity:styleOpacity.valueAsNumber / 100};
    if (!styleSize.closest('label').hidden) rule.size = styleSize.valueAsNumber;
    if (!styleSymbol.closest('label').hidden) rule.symbol = styleSymbol.value;
    styles[layerList.value] = rule;
    commitStyles('Style applied.');
  };
  byId('reset-scene-style').onclick = () => {
    delete styles[layerList.value];
    styleForm();
    commitStyles('Layer defaults restored.');
  };
  byId('export-scene-styles').onclick = () => download('H-twin_Layer_Styles.json', {version:1, layers:styles});
  byId('import-scene-styles').onchange = async event => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      if (file.size > 128000) throw Error('Style JSON exceeds 128 KB.');
      Object.assign(styles, validate(JSON.parse(await file.text())));
      styleForm();
      commitStyles('Styles imported.');
    } catch (error) { styleStatus.textContent = error.message; }
    finally { event.target.value = ''; }
  };
  window.addEventListener('hgac-style-map-layer', event => {
    mapLayerStyles.push(event.detail);
    applyMapStyles();
  });
  loadLayerList();

  const simulation = byId('scene-simulation');
  const depths = byId('simulation-depth');
  const heights = byId('simulation-height');
  const frames = byId('simulation-time');
  const message = byId('simulation-status');
  const showWater = byId('show-water');
  let currentJob, request, surface, pairs = [];
  const memory = new Map();
  function clearSurface() {
    request?.abort();
    request = undefined;
    surface = null;
    bridge('scene-water', {surface:null});
  }
  function frameFiles(input) {
    const files = new Map();
    for (const file of input.files) {
      const match = /_(\d+)\.tiff?$/i.exec(file.name);
      if (!match) throw Error('Use ArcGIS TIFF filenames ending in the original numeric timestamp.');
      const time = Number(match[1]);
      if (!Number.isSafeInteger(time) || files.has(time)) throw Error('Duplicate or invalid timestamp in ' + input.labels[0].textContent.trim());
      files.set(time, file);
    }
    return files;
  }
  function prepareFrames() {
    clearSurface();
    memory.clear();
    pairs = [];
    frames.replaceChildren();
    frames.disabled = true;
    if (!depths.files.length || !heights.files.length) {
      message.textContent = 'Select the ArcGIS Pro water depth and absolute height exports.';
      return;
    }
    try {
      const depth = frameFiles(depths), height = frameFiles(heights);
      if (depth.size !== height.size || [...depth.keys()].some(key => !height.has(key))) {
        throw Error('Choose one depth and one absolute-height TIFF for each matching timestamp.');
      }
      pairs = [...depth.keys()].sort((a,b) => a-b).map(key => [key, depth.get(key), height.get(key)]);
      frames.replaceChildren(...pairs.map(([time], index) => new Option((time / 100) + ' s', index)));
      frames.disabled = false;
      loadFrame();
    } catch (error) { message.textContent = error.message; }
  }
  async function uploadFrame(depth, height, signal) {
    const url = '/api/jobs/' + currentJob + '/simulation-frame';
    const options = {
      method:'POST', signal,
      headers:{'Content-Type':'application/octet-stream','X-Depth-Bytes':String(depth.size)},
      body:new Blob([depth, height]),
    };
    for (let retries = 3; ; retries--) {
      try { return await responseJson(url, options); }
      catch (error) {
        if (error.status !== 409 || retries === 0) throw error;
        await new Promise(resolve => setTimeout(resolve, 350));
        signal.throwIfAborted();
      }
    }
  }
  async function loadFrame() {
    clearSurface();
    if (!currentJob || frames.disabled) return;
    const [time, depth, height] = pairs[Number(frames.value)];
    const activeRequest = request = new AbortController();
    message.textContent = 'Preparing water surface…';
    try {
      let result = memory.get(time);
      if (!result) {
        if (depth.size + height.size > 64 * 1024 * 1024) throw Error('This pair exceeds 64 MiB.');
        result = await uploadFrame(depth, height, activeRequest.signal);
        if (request !== activeRequest) return;
        if (memory.size >= 4) memory.delete(memory.keys().next().value);
        memory.set(time, result);
      }
      surface = result;
      bridge('scene-water', {surface:showWater.checked ? surface : null});
      message.textContent = result.cells.length ? (time / 100) + ' s · Display grid ' +
        result.cellWidth.toFixed(2) + ' × ' + result.cellHeight.toFixed(2) + ' m' : 'No wet cells in this time step.';
    } catch (error) {
      if (request === activeRequest) message.textContent = error.message;
    }
  }
  depths.onchange = heights.onchange = prepareFrames;
  frames.onchange = loadFrame;
  byId('reload-simulation-frame').onclick = loadFrame;
  byId('clear-simulation').onclick = () => {
    depths.value = heights.value = '';
    prepareFrames();
    message.textContent = 'Select the ArcGIS Pro water depth and absolute height exports.';
  };
  showWater.onchange = () => bridge('scene-water', {surface:showWater.checked ? surface : null});
  byId('download-simulation-aoi').onclick = async () => {
    try {
      const doc = await responseJson('/api/jobs/' + currentJob + '/simulation-aoi');
      download('H-twin_' + currentJob.slice(0,8) + '_AOI.geojson', doc);
    } catch (error) { message.textContent = error.message; }
  };
  window.addEventListener('hgac-scene-result', event => {
    const id = event.detail.id;
    if (currentJob !== id) byId('clear-simulation').click();
    currentJob = id;
    mapLayerStyles = [];
    simulation.hidden = false;
    byId('simulation-dtm').href = '/jobs/' + id + '/downloads/dtm.tif';
  });
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== scene.contentWindow) return;
    if (event.data?.type === 'scene-options-ready') {
      layers = [...coreLayers, ...event.data.layers.map(source => [
        'ctx_' + source.id, source.name, isColor(source.color) ? source.color : '#446680', 24,
        source.symbol || (source.id === 'metro_stops' ? 'bus' : source.id === 'trees' ? 'tree' : 'circle'),
      ])];
      loadLayerList();
      bridge('scene-styles', {styles});
      if (surface && showWater.checked) bridge('scene-water', {surface});
    }
  });
})();
