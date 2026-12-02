const $=id=>document.getElementById(id);
// Bring forward browser preferences when the viewer keeps the same address.
try {
 for (const setting of ['settings', 'last-job', 'flood-url']) {
  const key = 'h-twin-' + setting;
  const saved = localStorage.getItem('htown-classic-' + setting);
  if (saved !== null && localStorage.getItem(key) === null) localStorage.setItem(key, saved);
 }
} catch {}
const map=L.map('map').setView([29.7525894,-95.3629750],15);
// HGAC_BASEMAP_SWITCH
const streets=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:20,maxNativeZoom:19,attribution:'© OpenStreetMap contributors'});
const imagery=L.tileLayer('https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',{maxZoom:20,maxNativeZoom:19,attribution:'Tiles © Esri & imagery contributors'}).addTo(map);
const layerControl=L.control.layers({'Aerial imagery':imagery,'Street map':streets},null,{position:'topright'}).addTo(map);
let publicMapLayers=[];
let layerSymbols={};
const symbolText={circle:'●',bus:'BUS',tree:'♣',rail:'R',water:'~',park:'P',building:'B'};
const basemapNotice=document.createElement('div');basemapNotice.style.cssText='padding:8px 18px;font-size:12px;color:#58717b';
basemapNotice.textContent='Selection basemap: Esri imagery. Point-cloud RGB uses your local H-GAC SID imagery.';
$('map').after(basemapNotice);
for(const layer of [imagery,streets]){
 layer.on('tileerror',()=>{if(map.hasLayer(layer))basemapNotice.textContent='Basemap could not load. Try the other layer at top right; check access to services.arcgisonline.com or tile.openstreetmap.org.';});
}
map.on('baselayerchange',e=>{basemapNotice.textContent='Selection basemap: '+e.name+'. Point-cloud RGB uses your local H-GAC SID imagery.';});

const SELECTION_STYLE={color:'#00d5ef',weight:3,fillColor:'#00d5ef',fillOpacity:.22};
const selected=new L.FeatureGroup().addTo(map);
map.addControl(new L.Control.Draw({edit:{featureGroup:selected},draw:{polygon:{allowIntersection:false,shapeOptions:SELECTION_STYLE},rectangle:{shapeOptions:SELECTION_STYLE},polyline:false,circle:false,marker:false,circlemarker:false}}));
let aoi=null,busy=false,job=null,savedStatus=null,profileRows=[],profileItems=[];
const pathFields={tile_index:'LiDAR tile-index shapefile (merged catalog)',lidar_folder:'LiDAR folder',pro_python:'ArcGIS Pro Python',imagery:'SID imagery folder',buildings:'Building footprints',sidewalks:'Sidewalk data',roads:'Road centerlines'};
const selectedTiles=new Map();
const tileMode=()=>document.querySelector('input[name=selection-mode]:checked').value==='tile';
let profileMapLayer=null,viewerReady=false,pendingProfile=[],tileRequest=null,tileTimer;
function toggleTile(feature){
 if(busy||!tileMode())return;
 const identity=(feature.properties.tile_index_source||'')+'|'+feature.properties.tile_name;
 if(selectedTiles.has(identity))selectedTiles.delete(identity);
 else{if(selectedTiles.size>=4){$('tile-status').textContent='Maximum 4 tiles. Click a selected tile to remove it.';return;}selectedTiles.set(identity,feature);}
 selected.clearLayers();
 for(const tile of selectedTiles.values()){
  const polygon=L.geoJSON(tile,{style:SELECTION_STYLE}).getLayers()[0];polygon.on('click',()=>toggleTile(tile));selected.addLayer(polygon);
 }
 selectionChanged();$('point-limit').value=Math.max(Number($('point-limit').value),25);
 $('tile-status').textContent=selectedTiles.size+' tile(s) selected. Point limit is editable; large selections need more time and memory.';
}
const tileLayer=L.geoJSON(null,{style:{color:'#111111',weight:1.5,fillColor:'#111111',fillOpacity:.04},onEachFeature:(feature,layer)=>{
 const label=document.createElement('span');label.textContent=feature.properties.tile_name+' · '+(feature.properties.tile_project||'')+' · use Select tiles mode to add/remove';layer.bindTooltip(label);
 layer.on('click',()=>toggleTile(feature));
}}).addTo(map);
async function loadTiles(fitCoverage=false){
 const input=$('path-tile_index');if(!input)return;
 if(!$('show-tiles').checked){map.removeLayer(tileLayer);return;}
 if(!map.hasLayer(tileLayer))tileLayer.addTo(map);
 tileRequest?.abort();tileRequest=new AbortController();$('tile-status').textContent='Reading visible tile outlines…';
 try{const b=map.getBounds();const result=await json('/api/tiles',{method:'POST',headers:{'Content-Type':'application/json'},signal:tileRequest.signal,body:JSON.stringify({tile_index:input.value,bounds:fitCoverage?[-180,-85,180,85]:[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()]})});
  if(fitCoverage&&result.coverage_bounds){const [w,s,e,n]=result.coverage_bounds;map.fitBounds([[s,w],[n,e]]);}
  tileLayer.clearLayers();tileLayer.addData(result);$('tile-status').textContent=result.index_count+' tile layer(s) loaded · '+result.returned+' visible tiles. Use Select tiles mode to choose tiles.'+(result.truncated?' Zoom in to see remaining outlines.':'');
 }catch(error){if(error.name!=='AbortError')$('tile-status').textContent='Tile outlines unavailable: '+error.message;}
}
map.on('moveend',()=>{clearTimeout(tileTimer);tileTimer=setTimeout(loadTiles,350);});
$('show-tiles').onchange=()=>loadTiles();$('reload-tiles').onclick=()=>loadTiles();$('zoom-tiles').onclick=()=>loadTiles(true);
function zoomProfile(){
 if(!pendingProfile.length)return;
 if(profileMapLayer){map.removeLayer(profileMapLayer);profileMapLayer=null;}
 const locations=pendingProfile.map(r=>[r.latitude,r.longitude]);
 profileMapLayer=L.polyline(locations,{color:'#e92b91',weight:5}).addTo(map);
 map.fitBounds(profileMapLayer.getBounds(),{padding:[45,45],maxZoom:19});
 if(viewerReady)$('scene').contentWindow.postMessage({type:'focus-profile',rows:pendingProfile},location.origin);
}
$('zoom-profile').onclick=zoomProfile;
window.addEventListener('message',event=>{
 if(event.origin===location.origin&&event.source===$('scene').contentWindow&&event.data?.type==='viewer-ready'){
  viewerReady=true;if($('auto-profile-zoom').checked&&pendingProfile.length)$('scene').contentWindow.postMessage({type:'focus-profile',rows:pendingProfile},location.origin);
 }
});
const number=(v,d=1)=>v==null?'No data':Number(v).toLocaleString(undefined,{maximumFractionDigits:d});
function selectionChanged(){
 const layers=selected.getLayers();
 aoi=layers.length?(tileMode()?{type:'FeatureCollection',features:layers.map(layer=>layer.toGeoJSON())}:layers[layers.length-1].toGeoJSON().geometry):null;
 $('process').disabled=busy||!aoi;
 const retry=$('retry-area');
 retry.hidden=!['failed','complete'].includes(savedStatus);
 retry.disabled=busy;
 retry.textContent=savedStatus==='complete'?'Rerun saved area':'Retry saved area';
 $('area-label').textContent=aoi?(tileMode()?selectedTiles.size+' tile(s): '+[...selectedTiles.values()].map(t=>t.properties.tile_name).join(', '):'Selected '+aoi.type+' · exact polygon clipping'):'Draw an area or switch to Select tiles';
}
for(const radio of document.querySelectorAll('input[name=selection-mode]'))radio.onchange=()=>{selectedTiles.clear();selected.clearLayers();selectionChanged();};
map.on(L.Draw.Event.CREATED,e=>{document.querySelector('input[name=selection-mode][value=draw]').checked=true;selectedTiles.clear();selected.clearLayers();e.layer.setStyle(SELECTION_STYLE);selected.addLayer(e.layer);selectionChanged();});
map.on('draw:edited',e=>{document.querySelector('input[name=selection-mode][value=draw]').checked=true;selectedTiles.clear();const edited=e.layers.getLayers()[0];selected.clearLayers();if(edited)selected.addLayer(edited);selectionChanged();});
map.on('draw:deleted',()=>{selectedTiles.clear();selected.clearLayers();selectionChanged();});
$('clear').onclick=()=>{selectedTiles.clear();selected.clearLayers();selectionChanged();};
async function json(url,options){const response=await fetch(url,options);const result=await response.json();if(!response.ok)throw Error(result.error||`HTTP ${response.status}`);return result;}
async function init(){
 try{const defaults=await json('/api/config');let saved={};try{saved=JSON.parse(localStorage.getItem('h-twin-settings')||'{}');}catch{}const config={...defaults,...saved};if(defaults.tile_index_sources||defaults.tile_index&&String(defaults.tile_index).includes('\n')){
 const old=String(saved.tile_index||'');
 if(!old||old.includes('USGS_TX_Houston_')||old.includes('Houston_All_Tiles.shp')){config.tile_index=defaults.tile_index;config.lidar_folder=defaults.lidar_folder;}
 }for(const [key,label] of Object.entries(pathFields)){
  const item=document.createElement('label');item.textContent=label;const input=document.createElement(key==='tile_index'?'textarea':'input');if(key==='tile_index')input.rows=5;input.id='path-'+key;input.value=Array.isArray(config[key])?config[key].join('\n'):(config[key]||'');item.append(input);$('paths').append(item);
 }
 layerSymbols=config.layer_symbols||{};
 for(const key of ['building_source','height_field','height_unit','height_kind','segmentation_python']){const input=$(key.replaceAll('_','-'));input.value=config[key]||({'building_source':'hgac_first','height_unit':'m','height_kind':'above_ground'}[key]||'');}
 $('segmentation-enabled').checked=!!config.segmentation_enabled;
 for(const cls of ['trees','roads'])$('segment-'+cls).checked=(config.segmentation_classes||['trees','roads']).includes(cls);
 const sources=await json('/api/public-sources');
 for(const source of sources){const label=document.createElement('label');label.className='check';label.title=source.note;
  const input=document.createElement('input');input.type='checkbox';input.value=source.id;input.className='public-source';input.checked=(config.public_layers||[]).includes(source.id);
  label.append(input,source.name);$('public-sources').append(label);addSymbolControl(source);}
 $('vertical-unit').value=config.vertical_unit;$('resolution').value=config.resolution;$('profile-spacing').value=config.profile_spacing_m||5;$('point-limit').value=(config.max_points||10000000)/1e6;
 $('all-crop-points').checked=config.max_points===0;$('point-limit').disabled=$('all-crop-points').checked;
 $('all-crop-points').onchange=()=>{$('point-limit').disabled=$('all-crop-points').checked;};
 $('display-points').value=String(config.display_max_points||0);
 $('path-tile_index').onchange=()=>loadTiles();loadTiles();
 $('limits').textContent=`Drawn-area limit: ${config.max_area_km2} km². Tile mode allows up to four tiles, subject to area/grid and point caps. ${config.max_points===0?'All accepted points retained':('Up to '+number(config.max_points,0)+' accepted points')}. Basemap requires internet; local processing uses your drives.`;
 const previous=localStorage.getItem('h-twin-last-job')||(await json('/api/jobs/latest')).id;
 if(previous){job=previous;await poll();}
 }catch(error){$('progress').textContent=error.message;}
}
$('process').onclick=()=>submitArea(false);
$('retry-area').onclick=()=>submitArea(true);
async function submitArea(retry){
 if(busy||(retry?!job:!aoi))return;
 try{
  const settings=Object.fromEntries(Object.keys(pathFields).map(key=>[key,$('path-'+key).value]));
  Object.assign(settings,{vertical_unit:$('vertical-unit').value,resolution:Number($('resolution').value),profile_spacing_m:Number($('profile-spacing').value),max_points:$('all-crop-points').checked?0:Number($('point-limit').value)*1e6,display_max_points:Number($('display-points').value),refresh_sid_index:$('refresh-sid').checked,refresh_lidar_index:$('refresh-lidar').checked,public_layers:[...document.querySelectorAll('.public-source:checked')].map(input=>input.value),refresh_public_context:$('refresh-public').checked});
  Object.assign(settings,{building_source:$('building-source').value,height_field:$('height-field').value.trim(),height_unit:$('height-unit').value,height_kind:$('height-kind').value,segmentation_enabled:$('segmentation-enabled').checked,segmentation_python:$('segmentation-python').value.trim(),segmentation_classes:['trees','roads'].filter(cls=>$('segment-'+cls).checked),layer_symbols:layerSymbols});
  localStorage.setItem('h-twin-settings',JSON.stringify(settings));
  busy=true;selectionChanged();$('progress').textContent='Submitting selected area…';
  const endpoint=retry?'/api/jobs/'+job+'/retry':'/api/jobs';
  const payload=retry?{settings}:{aoi,settings,selection_mode:tileMode()?'tile':'drawn'};
  const result=await json(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  job=result.id;savedStatus='queued';localStorage.setItem('h-twin-last-job',job);$('analysis').hidden=true;await poll();
 }catch(error){busy=false;selectionChanged();$('progress').textContent=error.message;}
}
$('refresh-analysis').onclick=async()=>{
 if(!job||busy)return;
 try{busy=true;$('refresh-analysis').disabled=true;selectionChanged();
  await json('/api/jobs/'+job+'/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});await poll();
 }catch(error){busy=false;$('refresh-analysis').disabled=false;selectionChanged();$('progress').textContent=error.message;}
};
async function poll(){
 try{
  const state=await json('/api/jobs/'+job);$('log').textContent=(state.log||[]).join('\n');$('progress').textContent=state.message;
  savedStatus=state.status;busy=['queued','running'].includes(state.status);$('refresh-analysis').disabled=busy;selectionChanged();
  if(busy){setTimeout(poll,1500);return;}
  if(state.status==='complete')await showResult(state);
 }catch(error){busy=false;selectionChanged();$('progress').textContent=error.message;}
}
async function showResult(state){
 window.dispatchEvent(new CustomEvent('hgac-scene-result', {detail:{id:state.id}}));
 viewerReady=false;$('scene').src=state.viewer;$('scene').hidden=false;$('empty-scene').hidden=true;$('empty-scene').style.display='none';
 try{await loadPublicContext(state.viewer);}catch(error){$('public-status').textContent='Public map overlay unavailable: '+error.message;}
 $('analysis').hidden=false;const s=state.summary;$('metrics').replaceChildren();
 const cards=[['Area',number(s.area_m2)+' m²'],['Accepted points',number(s.point_count,0)],['Points / m²',number(s.accepted_point_density_per_m2)],['RGB coverage',number(s.rgb_coverage_pct)+'%'],['Ground cell coverage',number(s.ground_cell_coverage_pct)+'%'],['Unclassified points',number(s.unclassified_point_pct)+'%'],['Vegetation-return cells',number(s.vegetation_return_cell_coverage_pct)+'%'],['Ground elevation range',number(s.ground_elevation_m.min)+'–'+number(s.ground_elevation_m.max)+' m']];
 for(const [label,value] of cards){const div=document.createElement('div');div.className='metric';const strong=document.createElement('strong');strong.textContent=value;div.append(strong,label);$('metrics').append(div);}
 $('buildings').textContent=`${number(s.buildings.count,0)} clipped building footprints · ${number(s.buildings.clipped_footprint_area_m2)} m² total. Median estimated height: ${number(s.buildings.height_m.median)} m. Height sources: ${JSON.stringify(s.buildings.height_sources)}.`;
 const terrain=s.terrain_analysis;
 $('terrain-summary').textContent=terrain?`Ground relief: ${number(terrain.relief_m)} m. Median slope: ${number(terrain.slope_deg.median)}°; 90th percentile: ${number(terrain.slope_deg.p90)}°. Valid-neighbor slope cells: ${number(terrain.slope_cell_coverage_pct)}%.`:'Run Update analyses for this completed area to calculate slope and relief.';
 const coverage=s.surface_coverage;
 $('coverage-summary').textContent=coverage?`Building footprint coverage: ${number(coverage.building_cover_pct)}%. Road polygons/buffers: ${number(coverage.road_cover_pct)}%. Sidewalk polygons/buffers: ${number(coverage.sidewalk_cover_pct)}%. Combined surface proxy: ${number(coverage.combined_cover_pct)}%. Road source-line length: ${number(coverage.road_source_line_length_m)} m.`:'';
 $('quality-indicators').replaceChildren();for(const indicator of s.quality_indicators||[]){const li=document.createElement('li');li.className=indicator.flagged?'quality-flag':'quality-pass';li.textContent=(indicator.flagged?'Review: ':'Within screening threshold: ')+indicator.message;$('quality-indicators').append(li);}
 $('limitations').replaceChildren();for(const note of s.limitations){const li=document.createElement('li');li.textContent=note;$('limitations').append(li);}
 $('download-select').replaceChildren();const outputs=[...state.downloads].sort((a,b)=>(a==='results.zip'?-1:b==='results.zip'?1:a.localeCompare(b)));
 for(const filename of outputs){const option=document.createElement('option');option.value=filename;option.textContent=filename==='results.zip'?'All outputs (ZIP)':filename;$('download-select').append(option);}
 const updateDownload=()=>{const name=$('download-select').value;$('download-link').href=`/jobs/${state.id}/downloads/${encodeURIComponent(name)}`;$('download-link').download=name;};
 $('download-select').onchange=updateDownload;updateDownload();
 profileItems=s.profiles;profileRows=await json(`/api/jobs/${state.id}/profiles`);$('profile-select').replaceChildren();
 for(let i=0;i<profileItems.length;i++){const p=profileItems[i];const option=document.createElement('option');option.value=i;option.textContent=`${p.layer} · ${p.feature_id} · part ${p.part}`;$('profile-select').append(option);}
 $('profile-select').disabled=!profileItems.length;$('profile-select').onchange=drawProfile;drawProfile();
}
function drawProfile(){
 const item=profileItems[Number($('profile-select').value)];if(!item){pendingProfile=[];$('profile-info').textContent='No intersecting road or sidewalk profiles.';$('profile-chart').replaceChildren();return;}
 const rows=profileRows.filter(r=>r.layer===item.layer&&r.feature_id===item.feature_id&&r.part===item.part);
 $('profile-info').textContent=`${item.profile_kind} · ${number(item.length_m)} m · ${item.valid_elevation_count}/${item.sample_count} valid elevations · max sampled absolute grade ${number(item.max_abs_grade_pct)}%. Gaps remain gaps.`;
 pendingProfile=rows;if($('auto-profile-zoom').checked)zoomProfile();
 const valid=rows.filter(r=>r.elevation_m!==''&&r.elevation_m!=null);if(!valid.length){$('profile-chart').textContent='DTM has no valid samples along this feature.';return;}
 const min=valid.reduce((v,r)=>Math.min(v,r.elevation_m),Infinity),max=valid.reduce((v,r)=>Math.max(v,r.elevation_m),-Infinity);
 const x=d=>40+d/Math.max(item.length_m,1)*270,y=z=>135-(z-min)/Math.max(max-min,.1)*105;
 let path='',last=false;for(const row of rows){if(row.elevation_m===''||row.elevation_m==null){last=false;continue;}path+=(last?'L':'M')+x(row.distance_m).toFixed(2)+','+y(row.elevation_m).toFixed(2)+' ';last=true;}
 $('profile-chart').innerHTML=`<svg viewBox="0 0 330 175" role="img" aria-label="Elevation profile"><path d="M40 25V140H315" fill="none" stroke="#a4bbc0"/><path d="${path}" fill="none" stroke="#16765c" stroke-width="2"/><text x="4" y="28" font-size="10">${max.toFixed(1)} m</text><text x="4" y="139" font-size="10">${min.toFixed(1)} m</text><text x="40" y="159" font-size="10">0 m</text><text x="250" y="159" font-size="10">${item.length_m.toFixed(1)} m</text></svg>`;
}
init();

async function loadPublicContext(viewer){
 for(const layer of publicMapLayers){map.removeLayer(layer);layerControl.removeLayer(layer);}publicMapLayers=[];
 const base=viewer.slice(0,viewer.lastIndexOf('/')+1);
 const manifest=await json(base+'data/manifest.json');const context=manifest.public_context;
 if(!context){$('public-status').textContent='This job has no public context. Select layers and process a new area.';return;}
 const failures=context.sources.filter(source=>source.status==='failed');
 $('public-status').textContent=context.layers.length+' public layers loaded. '+context.sources.map(source=>source.name+': '+(source.status==='failed'?'unavailable ('+source.error+')':source.clipped_features+' AOI features'+(source.cache_hit?' (cached)':''))).join(' | ');
 for(const source of context.layers){
  const data=await json(base+'data/'+source.file);
  const layer=L.geoJSON(data,{style:{color:source.color,weight:2,fillOpacity:.04},pointToLayer:(feature,latlng)=>L.marker(latlng,{icon:categoryIcon(source)}),
   onEachFeature:(feature,item)=>{const div=document.createElement('div'),title=document.createElement('strong');title.textContent=source.name;div.append(title);
    const note=document.createElement('p');note.textContent=source.note;div.append(note);
    for(const [key,value] of Object.entries(feature.properties||{})){if(value==null)continue;const line=document.createElement('div');line.textContent=key+': '+String(value);div.append(line);}item.bindPopup(div);}});
  layer._source=source;addSymbolControl(source);
  layer.addTo(map);layerControl.addOverlay(layer,source.name);publicMapLayers.push(layer);
  window.dispatchEvent(new CustomEvent('hgac-style-map-layer', {detail:{layer,source,icon:categoryIcon}}));
 }
}

function categoryIcon(source){
 const key=source.sceneSymbol||layerSymbols[source.id]||source.symbol||(source.id==='metro_stops'?'bus':source.id==='trees'?'tree':'circle');
 const node=document.createElement('span');node.textContent=symbolText[key]||symbolText.circle;
 if(key==='bus')node.innerHTML='<svg viewBox="0 0 32 32" width="25" height="25" aria-label="Bus stop"><rect x="6" y="3" width="20" height="23" rx="4" fill="currentColor"/><rect x="9" y="7" width="14" height="9" fill="white"/><circle cx="11" cy="22" r="2" fill="white"/><circle cx="21" cy="22" r="2" fill="white"/><path d="M10 25v4M22 25v4" stroke="currentColor" stroke-width="4"/></svg>';node.style.cssText='display:flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:5px;background:white;border:2px solid '+source.color+';color:'+source.color+';font:bold 12px Arial;box-shadow:0 1px 3px #555';
 return L.divIcon({html:node,className:'category-symbol',iconSize:[30,30],iconAnchor:[15,15]});
}
function addSymbolControl(source){
 if(document.getElementById('symbol-'+source.id))return;
 const label=document.createElement('label');label.textContent=source.name;const select=document.createElement('select');select.id='symbol-'+source.id;
 for(const [key,text] of Object.entries(symbolText)){const option=document.createElement('option');option.value=key;option.textContent=key+' ('+text+')';select.append(option);}
 select.value=layerSymbols[source.id]||source.symbol||(source.id==='metro_stops'?'bus':source.id==='trees'?'tree':'circle');
 select.onchange=()=>{layerSymbols[source.id]=select.value;for(const layer of publicMapLayers)if(layer._source.id===source.id)layer.eachLayer(item=>{if(item.setIcon)item.setIcon(categoryIcon(source));});
  let saved={};try{saved=JSON.parse(localStorage.getItem('h-twin-settings')||'{}');}catch{}saved.layer_symbols=layerSymbols;localStorage.setItem('h-twin-settings',JSON.stringify(saved));
  $('scene').contentWindow?.postMessage({type:'hgac-symbol',id:source.id,symbol:select.value},location.origin);};
 label.append(select);$('symbol-controls').append(label);
}

// Existing flood application remains independent: no forecast or AOI API is assumed.
(function configureFloodEmbed(){
 const input=$('flood-url'),frame=$('flood-dashboard'),link=$('open-flood'),status=$('flood-status');
 try{input.value=localStorage.getItem('h-twin-flood-url')||input.value;}catch{}
 function address(){const url=new URL(input.value.trim());if(!['http:','https:'].includes(url.protocol)||url.username||url.password)throw Error('Enter an HTTP or HTTPS dashboard address without credentials.');return url.href;}
 function updateLink(){try{link.href=address();return true;}catch(error){status.textContent=error.message;return false;}}
 updateLink();input.addEventListener('change',updateLink);
 $('load-flood').onclick=()=>{if(!updateLink())return;const url=address();try{localStorage.setItem('h-twin-flood-url',url);}catch{}
  frame.hidden=false;frame.src=url;status.textContent='Dashboard view requested. If it is blank or refuses to connect, use Open in new tab and check that the flood app is running. Its selections remain independent.';};
 $('unload-flood').onclick=()=>{frame.removeAttribute('src');frame.hidden=true;status.textContent='Embedded view closed. The flood application continues running in its own terminal.';};
})();

// Full-page scene keeps the existing iframe and camera state.
const scenePanel=$('scene-panel'),expandScene=$('expand-scene');
function setSceneExpanded(expanded){
 scenePanel.classList.toggle('scene-expanded',expanded);
 document.body.classList.toggle('scene-expanded',expanded);
 expandScene.textContent=expanded?'Exit full page':'Full page view';
 expandScene.setAttribute('aria-pressed',String(expanded));
}
expandScene.addEventListener('click',()=>setSceneExpanded(!scenePanel.classList.contains('scene-expanded')));
window.addEventListener('keydown',event=>{if(event.key==='Escape')setSceneExpanded(false);});
window.addEventListener('message',event=>{
 if(event.origin===location.origin&&event.source===$('scene').contentWindow&&event.data?.type==='exit-scene-expanded'){
  setSceneExpanded(false);expandScene.focus();
 }
});
