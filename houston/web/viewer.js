import { createSceneOverlays } from '/scene_overlays.js';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
const categoryTextures=new Map();
const $ = id => document.getElementById(id);
const renderer = new THREE.WebGLRenderer({antialias:true});
renderer.setPixelRatio(Math.min(devicePixelRatio,2));
renderer.setSize(innerWidth,innerHeight);
renderer.outputColorSpace=THREE.SRGBColorSpace;
$('viewport').append(renderer.domElement);
const scene = new THREE.Scene();scene.background=new THREE.Color('#9bb6c4');
const camera = new THREE.PerspectiveCamera(50,innerWidth/innerHeight,1,100000);
const controls = new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.maxPolarAngle=Math.PI*.49;
scene.add(new THREE.HemisphereLight(0xdaf0ff,0x536545,2.1));
const sun = new THREE.DirectionalLight(0xfff3d8,2.3);sun.position.set(-1000,1800,800);scene.add(sun);
const colors = {terrain:0x76977a,buildings:0xc1cbd0,roads:0x384750,sidewalks:0xe0d8c9,canopy:0x3b8454,points:0xffffff};
const names = {terrain:'Terrain / aerial imagery',buildings:'Buildings',roads:'Road surfaces',sidewalks:'Sidewalk surfaces',canopy:'Canopy samples',points:'LiDAR points'};
const visible = Object.fromEntries(Object.keys(names).map(k=>[k,true]));
const materials = Object.fromEntries(Object.entries(colors).map(([k,color])=>[k,new THREE.MeshStandardMaterial({color,roughness:.9,side:THREE.DoubleSide})]));
const active=new Map(),pending=new Set(),failed=new Set();let manifest,frame=0;
const sceneOverlays = createSceneOverlays(scene, active, categoryTexture);
const radiusInput=$('point-radius'),radiusValue=$('point-radius-value');
radiusInput.oninput=()=>{const r=Number(radiusInput.value);radiusValue.textContent=r.toFixed(1)+' px';for(const group of active.values())group.getObjectByName('points').traverse(o=>{if(o.isPoints)o.material.size=r*2;});};

for(const [k,name] of Object.entries(names)){
 const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.checked=true;
 input.onchange=()=>{visible[k]=input.checked;for(const group of active.values())group.getObjectByName(k).visible=input.checked;};label.append(input,name);$('layers').append(label);
}
function pointColors(data){
 const palette={2:[.45,.65,.3],3:[.25,.85,.35],4:[.2,.65,.3],5:[.1,.45,.2],6:[1,.55,.2],9:[.2,.6,1],17:[.85,.75,.3]};
 const linear=v=>{v/=255;return v<=.04045?v/12.92:Math.pow((v+.055)/1.055,2.4);};
 const useRGB=$('point-colors').value==='aerial'&&data.rgb?.length===data.classes.length*3;
 const result=new Float32Array(data.classes.length*3);
 for(let i=0;i<data.classes.length;i++){
  if(useRGB&&data.rgb_valid?.[i]!==false&&data.rgb_valid?.[i]!==0){for(let c=0;c<3;c++)result[i*3+c]=linear(data.rgb[i*3+c]);}
  else result.set(palette[data.classes[i]]||[.75,.8,.85],i*3);
 }
 return result;
}
async function readBinaryPoints(data){
 if(data.format!=='xyzrgbclass-valid-v1')return data;
 const response=await fetch(`data/${data.file}`);if(!response.ok)throw Error('Point file HTTP '+response.status);
 const buffer=await response.arrayBuffer();if(buffer.byteLength!==data.count*17)throw Error('Point file size mismatch');
 const view=new DataView(buffer),positions=new Float32Array(data.count*3),classes=new Uint8Array(data.count),rgb=new Uint8Array(data.count*3),valid=new Uint8Array(data.count);
 for(let i=0;i<data.count;i++){const offset=i*17;for(let c=0;c<3;c++){positions[i*3+c]=view.getFloat32(offset+c*4,true);rgb[i*3+c]=view.getUint8(offset+12+c);}classes[i]=view.getUint8(offset+15);valid[i]=view.getUint8(offset+16);}
 return {positions,classes,rgb:data.has_rgb?rgb:null,rgb_valid:valid};
}
$('point-colors').onchange=()=>{for(const group of active.values())group.getObjectByName('points').traverse(o=>{if(o.isPoints&&o.userData.pointData)o.geometry.setAttribute('color',new THREE.BufferAttribute(pointColors(o.userData.pointData),3));});};
function polygons(geometry){return geometry.type==='Polygon'?[geometry.coordinates]:geometry.type==='MultiPolygon'?geometry.coordinates:[];}
function shape(poly){
 const outer=poly[0].map(([x,y])=>new THREE.Vector2(x,y));const s=new THREE.Shape(outer);
 for(const hole of poly.slice(1))s.holes.push(new THREE.Path(hole.map(([x,y])=>new THREE.Vector2(x,y))));return s;
}
function sample(tile,x,y){
 const {cells,heights}=tile.terrain,[x0,y0,x1,y1]=tile.bounds;
 const c=THREE.MathUtils.clamp((x-x0)/(x1-x0)*cells,0,cells),r=THREE.MathUtils.clamp((y1-y)/(y1-y0)*cells,0,cells);
 const c0=Math.floor(c),r0=Math.floor(r),c1=Math.min(c0+1,cells),r1=Math.min(r0+1,cells),u=c-c0,v=r-r0,n=cells+1;
 return (1-v)*((1-u)*heights[r0*n+c0]+u*heights[r0*n+c1])+v*((1-u)*heights[r1*n+c0]+u*heights[r1*n+c1]);
}
function terrainGeometry(tile){
 const {cells,heights}=tile.terrain,n=cells+1,[x0,y0,x1,y1]=tile.bounds,pos=[],uv=[],indices=[];
 for(let r=0;r<n;r++)for(let c=0;c<n;c++){pos.push(x0+c/cells*(x1-x0),heights[r*n+c],-(y1-r/cells*(y1-y0)));uv.push(c/cells,1-r/cells);}
 for(let r=0;r<cells;r++)for(let c=0;c<cells;c++){const a=r*n+c,b=a+1,d=a+n,e=d+1;indices.push(a,d,b,b,d,e);}
 const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(pos,3));g.setAttribute('uv',new THREE.Float32BufferAttribute(uv,2));g.setIndex(indices);g.computeVertexNormals();return g;
}
async function load(entry){
 if(active.has(entry.id)||pending.has(entry.id)||failed.has(entry.id))return;
 pending.add(entry.id);
 try{
  const res=await fetch(`data/${entry.file}`);if(!res.ok)throw Error(`${entry.file}: HTTP ${res.status}`);const tile=await res.json();if(tile.points?.format)tile.points=await readBinaryPoints(tile.points);
  const group=new THREE.Group();for(const k of Object.keys(names)){const layer=new THREE.Group();layer.name=k;layer.visible=visible[k];group.add(layer);}
  const terrainMat=materials.terrain.clone();if(tile.texture){const texture=await new THREE.TextureLoader().loadAsync(`data/${tile.texture}`);texture.colorSpace=THREE.SRGBColorSpace;texture.anisotropy=Math.min(8,renderer.capabilities.getMaxAnisotropy());terrainMat.map=texture;terrainMat.color.set(0xffffff);terrainMat.transparent=true;}
  group.getObjectByName('terrain').add(new THREE.Mesh(terrainGeometry(tile),terrainMat));
  for(const b of tile.buildings)for(const poly of polygons(b.geometry)){
   const geom=new THREE.ExtrudeGeometry(shape(poly),{depth:b.height_m,bevelEnabled:false,steps:1});geom.rotateX(-Math.PI/2);geom.translate(0,b.base_m,0);
   const mesh=new THREE.Mesh(geom,materials.buildings);mesh.userData.building=b;group.getObjectByName('buildings').add(mesh);
  }
  for(const kind of ['roads','sidewalks'])for(const surface of tile[kind])for(const poly of polygons(surface.geometry)){
   const geometry=new THREE.ShapeGeometry(shape(poly));const a=geometry.attributes.position;
   // Densify triangulated surfaces so long roads follow terrain between their source vertices.
   const flat=geometry.toNonIndexed(),p=flat.attributes.position,out=[];
   function emit(A,B,C,depth=0){
    const d=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1]);
    const edges=[d(A,B),d(B,C),d(C,A)];const k=edges.indexOf(Math.max(...edges));
    if(edges[k]>16&&depth<12){const v=[A,B,C],a=v[k],b=v[(k+1)%3],c=v[(k+2)%3],m=[(a[0]+b[0])/2,(a[1]+b[1])/2];emit(a,m,c,depth+1);emit(m,b,c,depth+1);}
    else for(const [x,y] of [A,B,C])out.push(x,sample(tile,x,y)+(kind==='roads'?.12:.2),-y);
   }
   for(let i=0;i<p.count;i+=3)emit([p.getX(i),p.getY(i)],[p.getX(i+1),p.getY(i+1)],[p.getX(i+2),p.getY(i+2)]);
   const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(out,3));g.computeVertexNormals();geometry.dispose();if(flat!==geometry)flat.dispose();group.getObjectByName(kind).add(new THREE.Mesh(g,materials[kind]));
  }
  if(tile.canopy.length){
   const geometry=new THREE.SphereGeometry(1,8,5),mesh=new THREE.InstancedMesh(geometry,materials.canopy,tile.canopy.length),dummy=new THREE.Object3D();
   tile.canopy.forEach(([x,y,base,h,r],i)=>{dummy.position.set(x,base+h*.7,-y);dummy.scale.set(r,h*.3,r);dummy.updateMatrix();mesh.setMatrixAt(i,dummy.matrix);});group.getObjectByName('canopy').add(mesh);
  }
  if(tile.points?.positions.length){
   const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.BufferAttribute(tile.points.positions instanceof Float32Array?tile.points.positions:new Float32Array(tile.points.positions),3));
   geometry.setAttribute('color',new THREE.BufferAttribute(pointColors(tile.points),3));
   const material=new THREE.PointsMaterial({size:Number(radiusInput.value)*2,vertexColors:true,sizeAttenuation:false});const cloud=new THREE.Points(geometry,material);cloud.userData.pointData=tile.points;group.getObjectByName('points').add(cloud);
  }
  addPublicContext(tile,group);
  sceneOverlays.styleTile(group);
  active.set(entry.id,group);scene.add(group);
 }catch(e){console.error(e);failed.add(entry.id);$('status').textContent=`Tile error: ${e.message}`;}
 finally{pending.delete(entry.id);}
}
function dispose(group){
 scene.remove(group);group.traverse(o=>{if(o.geometry)o.geometry.dispose();if(o.material&&!Object.values(materials).includes(o.material)){if(!o.material.map?.userData.sharedSceneSymbol)o.material.map?.dispose();o.material.dispose();}});
}
function stream(){
 if(!manifest)return;
 const radius=Math.max(manifest.tile_size_m*1.8,camera.position.distanceTo(controls.target)*1.3);
 const desired=manifest.tiles.filter(t=>{const [x0,y0,x1,y1]=t.bounds;const x=THREE.MathUtils.clamp(controls.target.x,x0,x1),y=THREE.MathUtils.clamp(-controls.target.z,y0,y1);return Math.hypot(x-controls.target.x,y+controls.target.z)<=radius;}).sort((a,b)=>{const dist=t=>Math.hypot((t.bounds[0]+t.bounds[2])/2-controls.target.x,(t.bounds[1]+t.bounds[3])/2+controls.target.z);return dist(a)-dist(b);});
 const keep=new Set(desired.map(t=>t.id));for(const [id,g] of active)if(!keep.has(id)){dispose(g);active.delete(id);}
 for(const t of desired){if(pending.size>=4)break;load(t);}
 if(!failed.size)$('status').textContent=`${active.size}/${manifest.tiles.length} tiles loaded · ${pending.size} loading`;
}
function reset(){const [x0,y0,x1,y1]=manifest.bounds,span=Math.max(x1-x0,y1-y0);controls.target.set((x0+x1)/2,0,-(y0+y1)/2);camera.position.copy(controls.target).add(new THREE.Vector3(span*.5,span*.85,span*.8));controls.update();stream();}
$('home').onclick=()=>manifest&&reset();
const ray=new THREE.Raycaster();let down;
renderer.domElement.addEventListener('pointerdown',e=>{down=[e.clientX,e.clientY];});
renderer.domElement.addEventListener('pointerup',e=>{
 if(!down||Math.hypot(e.clientX-down[0],e.clientY-down[1])>5)return;
 ray.setFromCamera(new THREE.Vector2(e.clientX/innerWidth*2-1,1-e.clientY/innerHeight*2),camera);
 const hit=ray.intersectObjects([...active.values()].filter(g=>g.getObjectByName('buildings').visible).map(g=>g.getObjectByName('buildings')),true)[0];
 if(hit){const b=hit.object.userData.building;$('selection').textContent=`Building ${b.id}\nHeight: ${b.height_m.toFixed(2)} m / ${(b.height_m/0.3048).toFixed(1)} ft\nHeight source: ${b.height_source}\nFootprint source: ${b.footprint_source||'configured'}\nBase elevation: ${(b.base_m+manifest.elevation_origin_m).toFixed(2)} m\nDatum: ${manifest.vertical_datum}`;}
});
let profileHighlight=null;
function focusProfile(rows){
 if(!manifest||!Array.isArray(rows)||!rows.length||rows.length>100000)return;
 const points=rows.filter(r=>Number.isFinite(r.world_x_m)&&Number.isFinite(r.world_y_m));if(!points.length)return;
 if(profileHighlight){scene.remove(profileHighlight);profileHighlight.traverse(o=>{o.geometry?.dispose();o.material?.dispose();});}
 profileHighlight=new THREE.Group();const bound=new THREE.Box3();
 const positions=[];let previous=null;
 for(const row of points){
  const z=Number.isFinite(row.world_z_m)?row.world_z_m:controls.target.y;
  const point=new THREE.Vector3(row.world_x_m,z+.4,-row.world_y_m);bound.expandByPoint(point);
  if(Number.isFinite(row.world_z_m)){
   if(previous)positions.push(...previous.toArray(),...point.toArray());previous=point;
  }else previous=null;
 }
 if(positions.length){const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));
  profileHighlight.add(new THREE.LineSegments(geometry,new THREE.LineBasicMaterial({color:0xff2d93,depthTest:false})));}
 scene.add(profileHighlight);const center=bound.getCenter(new THREE.Vector3()),size=bound.getSize(new THREE.Vector3());
 const distance=Math.max(size.x,size.z,30)*1.2;controls.target.copy(center);
 camera.position.set(center.x+distance*.7,center.y+distance*.8,center.z+distance*.7);controls.update();stream();
}
window.addEventListener('message',event=>{
 if(event.origin===location.origin&&event.source===window.parent&&event.data?.type==='focus-profile')focusProfile(event.data.rows);
});
window.addEventListener('resize',()=>{camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight);});
renderer.setAnimationLoop(()=>{controls.update();if(++frame%30===0)stream();renderer.render(scene,camera);});
try{const res=await fetch('data/manifest.json');if(!res.ok)throw Error('No real scene is available. Start app_server.py and process a selected area.');manifest=await res.json();// HGAC_REAL_DATA_ONLY
if(/synthetic|fictitious/i.test(manifest.name||'')||manifest.vertical_datum==='synthetic'){
 manifest=null;
 $('description').textContent='No real-data scene has been processed yet.';
 throw Error('Bundled demo blocked. Open http://127.0.0.1:5219/ using app_server.py, draw an area, and click Process selected area.');
}
if(manifest.schema_version!==1)throw Error('Unsupported tile schema');registerPublicContext(manifest);$('description').textContent=`${manifest.name} · ${manifest.counts.lidar_display_points ? manifest.counts.lidar_display_points.toLocaleString()+' LiDAR points' : manifest.counts.buildings+' buildings'} · metric GIS coordinates`;
 const canopyNote=document.createElement('p');canopyNote.textContent='Canopy ellipsoids are height-grid samples, not surveyed individual trees. Road widths may be defaults; no traffic or flood model is running.';$('notes').append(canopyNote);
 for(const note of manifest.notes){const p=document.createElement('p');p.textContent=note;$('notes').append(p);}reset();window.houston={manifest,active,failed,scene,renderer};
 sceneOverlays.ready(manifest);
 window.parent.postMessage({type:"viewer-ready"},location.origin);
}catch(e){$('status').textContent=e.message;$('description').textContent='No compiled data available';console.error(e);}

function registerPublicContext(manifest){
 for(const source of manifest.public_context?.layers||[]){
  const key='ctx_'+source.id;names[key]=source.name;visible[key]=true;
  const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.checked=true;
  input.onchange=()=>{visible[key]=input.checked;for(const group of active.values()){const layer=group.getObjectByName(key);if(layer)layer.visible=input.checked;}};
  label.append(input,source.name);label.title=source.note;$('layers').append(label);
 }
 for(const source of manifest.public_context?.sources||[]){
  const p=document.createElement('p');p.textContent=source.name+': '+(source.status==='failed'?'Unavailable - '+source.error:source.clipped_features+' AOI features. '+source.note)+' Attribution: '+(source.copyright||source.name);$('notes').append(p);
 }
}
function addPublicContext(tile,group){
 for(const source of manifest.public_context?.layers||[]){
  const points=[],lines=[];
  const vertex=([x,y])=>[x,sample(tile,x,y)+.35,-y];
  function path(coords){for(let i=1;i<coords.length;i++){
   const [x0,y0]=coords[i-1],[x1,y1]=coords[i];const n=Math.min(128,Math.max(1,Math.ceil(Math.hypot(x1-x0,y1-y0)/16)));
   for(let j=0;j<n;j++){lines.push(...vertex([x0+(x1-x0)*j/n,y0+(y1-y0)*j/n]),...vertex([x0+(x1-x0)*(j+1)/n,y0+(y1-y0)*(j+1)/n]));}
  }}
  function geometry(g){
   if(g.type==='Point')points.push(...vertex(g.coordinates));
   else if(g.type==='MultiPoint')g.coordinates.forEach(p=>points.push(...vertex(p)));
   else if(g.type==='LineString')path(g.coordinates);
   else if(g.type==='MultiLineString'||g.type==='Polygon')g.coordinates.forEach(path);
   else if(g.type==='MultiPolygon')g.coordinates.forEach(p=>p.forEach(path));
   else if(g.type==='GeometryCollection')g.geometries.forEach(geometry);
  }
  for(const feature of tile.public_context||[])if(feature.id===source.id)geometry(feature.geometry);
  const layer=group.getObjectByName('ctx_'+source.id);if(!layer)continue;
  if(lines.length){const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(lines,3));layer.add(new THREE.LineSegments(g,new THREE.LineBasicMaterial({color:source.color})));}
  if(points.length){const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(points,3));layer.add(new THREE.Points(g,new THREE.PointsMaterial({color:0xffffff,map:categoryTexture(source.symbol|| (source.id==='metro_stops'?'bus':source.id==='trees'?'tree':'circle'),source.color),transparent:true,alphaTest:.1,size:24,sizeAttenuation:false})));}
 }
}


function categoryTexture(symbol,color){
 const key=symbol+color;if(categoryTextures.has(key))return categoryTextures.get(key);
 const c=document.createElement('canvas');c.width=c.height=64;const ctx=c.getContext('2d');ctx.fillStyle='white';ctx.fillRect(3,3,58,58);ctx.strokeStyle=color;ctx.lineWidth=4;ctx.strokeRect(3,3,58,58);ctx.fillStyle=color;ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='bold 23px Arial';ctx.fillText(({circle:'●',bus:'BUS',tree:'♣',rail:'R',water:'~',park:'P',building:'B'})[symbol]||'●',32,32);
 if(symbol==='bus'){ctx.clearRect(0,0,64,64);ctx.fillStyle='white';ctx.fillRect(0,0,64,64);ctx.fillStyle=color;ctx.fillRect(15,8,34,43);ctx.fillRect(18,48,6,10);ctx.fillRect(40,48,6,10);ctx.fillStyle='white';ctx.fillRect(20,15,24,17);ctx.beginPath();ctx.arc(23,43,3,0,Math.PI*2);ctx.arc(41,43,3,0,Math.PI*2);ctx.fill();}
 const texture=new THREE.CanvasTexture(c);texture.colorSpace=THREE.SRGBColorSpace;categoryTextures.set(key,texture);return texture;
}
window.addEventListener('message',event=>{
 if(event.origin!==location.origin||event.data?.type!=='hgac-symbol')return;
 const source=manifest?.public_context?.layers.find(s=>s.id===event.data.id);if(!source)return;source.symbol=event.data.symbol;
 for(const group of active.values())group.getObjectByName('ctx_'+source.id)?.traverse(o=>{if(o.isPoints){o.material.map=categoryTexture(source.symbol,source.color);o.material.needsUpdate=true;}});
});
