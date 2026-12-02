# H-twin

H-twin is the Houston–Galveston LiDAR, aerial imagery, and 3D GIS viewer. This package includes the classic dashboard, the Flood Dashboard visibility setting, ArcGIS Pro rainfall results in the 3D scene, and layer symbology presets.

## Start on Windows

Extract the ZIP to the parent directory so the project folder is `H:\Test_Del\Digital_twin\H-twin`. Finish any running GIS jobs and close the current viewer before switching. Open ArcGIS Pro and sign in. In Anaconda PowerShell, run:

```powershell
$project = 'H:\Test_Del\Digital_twin\H-twin'
python -u -E -X utf8 (Join-Path $project 'houston\user_runtime.py') --project $project
```

A new account or project uses a private environment under `%LOCALAPPDATA%\HGAC\H-twin`. First launch installs the Python dependencies. For the optional Overture fallback, add `--install-overture`. Confirm the four LiDAR indexes and your local aerial and vector source paths in **Processing and settings**. Process a small area first.

## Reuse an existing private runtime

If your previous launch printed **Your private runtime and outputs**, copy the full directory from that line into `$runtime`. Launch with the extra argument below. The existing Python environment, GIS settings, and completed jobs are reused at their current paths. The launcher refreshes the application code in that runtime. Keep the same browser address and port to carry over your saved browser preferences.

```powershell
$runtime = Read-Host 'Existing private runtime directory'
python -u -E -X utf8 (Join-Path $project 'houston\user_runtime.py') --project $project --runtime $runtime
```

If GIS settings point to files inside the previous project folder, keep those files accessible or update their paths in **Processing and settings**. A direct launch with `houston\app_server.py` uses that project’s own jobs and settings. To carry those forward, copy its `houston\app_settings.json` and `houston\app_jobs` into the new project and launch the new project's `houston\app_server.py` with your existing working Python interpreter.

## Use 3D rainfall results

1. Process a drawn area or one or more LiDAR tiles. Open **ArcGIS Pro rainfall simulation**. Download the completed area's GeoJSON and the DTM if needed.
2. Open a projected local scene in **ArcGIS Pro Advanced**. Convert the GeoJSON to a polygon feature class with **JSON To Features** and add it to the scene as a reference for the simulation extent. Configure the elevation surface and any contributing 3D layers. For edge flow, you can model an extent that extends beyond the viewer selection if you have terrain coverage there.
3. From **Analysis → Simulation → Rainfall**, set the region and configure rainfall rate, duration, infiltration, and any other scenario inputs in ArcGIS Pro. Run the simulation.
4. In **Simulation → Export → Analysis Results**, export **Water Depth** and **Water Absolute Height** together as **TIF files**, using **meters** and matching time steps. The absolute height must use a vertical datum compatible with the viewer's LiDAR. Keep the original numeric timestamp at the end of each filename. Start with a few time steps for the first check.
5. Back in the viewer, select each group of TIFFs in its corresponding field. Use **Simulation time** to change frames. Use **Show water in 3D** to check the scene with and without water.

The viewer uses water depth to identify wet cells and absolute water height to place their surfaces. It reprojects onto a display grid of at most 256 cells on the longer side, excludes NoData, and draws only cells fully inside the saved area. The display grid may omit narrow or disconnected wet cells, especially near edges. Use the original ArcGIS results for depth measurement. TIFFs are read by the local viewer service. Select pairs up to 64 MiB per time step. Selected files and frames are cleared on browser reload or when switching to a different completed area.

[Create a flood simulation scenario](https://pro.arcgis.com/en/pro-app/3.5/help/mapping/simulation/create-a-flood-simulation-scenario.htm) · [Export a simulation analysis](https://pro.arcgis.com/en/pro-app/3.5/help/mapping/simulation/share-a-simulation.htm)

## Show or hide the Flood Dashboard

Uncheck **Show flood dashboard** to hide the separate Flood Dashboard and unload its embedded page. The browser remembers your choice. Recheck the box to bring back the panel and click **Load flood dashboard** if you want to reconnect. The 3D rainfall result has its own visibility control.

## Apply and share styles

Open **Layer symbology** and choose a layer. Set **Color** and **Opacity**. LiDAR and public point layers also expose point size, and public layers expose a choice of marker symbols. Click **Apply style** to see the change in the 3D viewer. Public layer styles also update their overlays in the selection map. **Reset layer** restores the built-in style. **Export styles** saves your edits as JSON. **Import styles** merges a preset with your existing styles.

For an ArcGIS Pro `.lyrx`, save one feature layer with **Single Symbol** rendering and an RGB symbol. Run this in the ArcGIS Pro Python Command Prompt from the extracted folder. The converter transfers the basic color and opacity. ArcGIS Pro's line patterns, complex markers, outlines, and classified renderers require styling through other means.

```powershell
python .\tools\arcgis_layer_style.py .\Buildings.lyrx buildings .\Buildings_Style.json
```

Import the output under **Layer symbology**. Core layer IDs are `terrain`, `buildings`, `roads`, `sidewalks`, `canopy`, `points`, and `water`. Public IDs use `ctx_` plus the source ID, for example `ctx_metro_stops`. Export an edited style to see the ID for that layer.
