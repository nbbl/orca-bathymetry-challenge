# Orca Bathymetry Challenge

This project implements a solution to the [Orca batyhmetry challenge](https://github.com/orca-io/orca-challenges/tree/master/challenge-bathymetry).

This README explains the setup, execution, and high-level design decisions of the project. Further documentation can be found in the two files containing the logic of the processing pipeline:
- `src/contour_lines.py` contains the processing functions which transform a point cloud into contour polygons which can be displayed in a browser. Each of the relevant functions has a Python docstring.
- `src/contour_lines.ipynb` is a Jupyter notebook which runs through all the steps of the processing pipeline, plots intermediate results, and explains design and parameters of the pipeline.

## Project Setup and Run-Through

### Requirements
The following packages should be installed on your system so that you can set up this project: 
- [uv](https://docs.astral.sh/uv/#installation) for installing Python venv, Python packages, and running Jupyter.
- [Docker](https://docs.docker.com/get-started/get-docker/) for running PostGIS DB and Martin MVT server.
- web browser for accessing Jupyter notebook and for displaying bathymetry contour lines via maplibre-gl.

### Installation and Execution
Open a shell within the project folder and execute the following commands:
1. `uv sync` installs a virtual Python environment containing a Python interpreter and the dependencies of the project. 
2. `uv run --with jupyter jupyter lab` installs Jupyter dependencies and starts a Jupyter server with GUI available in the browser. You are now almost ready to execute the processing pipeline, however, the last step of the pipeline requires additional setup. See the next point.
3. `docker compose up` builds and starts two Docker containers: `postgis` and `martin`. The former is the database into which the pipeline run in the Jupyter notebook exports its results. `martin` is a MVT server which is configured to serve the contour polygons from the database.
4. Access the Jupyter GUI by opening http://localhost:8888 in your browser. Select `src/contour_lines.ipynb`. You can now run all steps of this notebook, or run them one by one, inspect intermediate results, and make adjustments. One dataset included in the repo is preselected and should not require adaptations in the notebook to complete its run. The last cell in the notebook exports the results to the database.
5. Access the web app by opening `index.html` as a page in your browser. The URL should be of the form `file:///<path-to-project>/index.html`. Depending on the dataset(s) you processed, you might need to pan and zoom the view to the surveyed area. To find this area more easily you can refer to the CRS information printed at the beginning of the notebook.

### Extending With More Surveys and Results
There are some survey datasets gathered from [USACE eHydro](https://www.sam.usace.army.mil/Missions/Spatial-Data-Branch/eHYDRO/) included in folder `data` of this repo. The datasets provided by USACE eHydro contain many files which are not needed for the processing pipeline here. On the other hand, the processing pipeline expects a metadata file which is not part of the original dataset. The following section explains how to adapt downloaded datasets to use them in the pipeline. See also section [Assumptions and Limitations](#assumptions-and-limitations) for the expected survey data format.

1. Download a recent survey dataset via the [ArcGIS dashboard](https://www.arcgis.com/apps/dashboards/4b8f2ba307684cf597617bf1b6d2f85d) for USACE eHydro. Choose option "All Data". This should give you a `.zip` archive containing multiple files.
2. Ensure that the archive folder contains a file with the same name stem as the folder itself but using a `.xyz` suffix, for example `CEMVN_VSO_SW_00_ODSX_20260923_PA/SW_00_ODSX_20260923_PA.XYZ`.  There might be additional `.XYZ` files offering a higher point density, for example `*_A.XYZ` or `*_FULL.XYZ`, see also the README of the datasets for more info on these files. These denser point clouds might offer more precision, however, I suspect that they do not offer better contours at level of detail which is typically useful. Note that these can be used in principle, but this will require renaming because the function reading the point clouds assumes the same name for folder and file stem.
3. Ensure that the `.xyz` file only contains three float values per row, separated by whitespace. The `.xyz` files of some datasets contain lines with a different format in the beginning which will require removal.
4. Add a `.yml` file with the same name stem as the `.xyz` file to the same folder, for example `CEMVN_VSO_SW_00_ODSX_20260923_PA/SW_00_ODSX_20260923_PA.yml`. This file needs to contain the following fields:
	- `survey`
		- `crs:` coordinate reference system identifier of the survey, for example "ESRI:102726" . This needs to be a projected CRS. It can usually be found in the PDF plot sheet which is part of the dataset.
	- `proc_params`
		- `depth_sign:` `1.` if depths (third coordinate) in `.xyz` have positive sign, `-1.` if they have a negative sign.
		- `depth_levels:` monotonically increasing list of positive values serving as depth values (in meters) at which
        contour geometry boundaries will be generated.	
        - `grid_resolution:` height and width of one cell used in the rasterized DEM intermediate result, provided in `.xyz` horizontal distance units, i.e. foot. 
		- `max_point_dist:` maximum distance between points of point cloud,  provided in `.xyz` horizontal distance units, i.e. foot. The result is masked outside of this area.
		- `smooth:` Standard deviation of Gaussian filter used for smoothing, provided in grid cells, e.g. if `grid_resolution` = 5.0 (foot) and `smooth` = 10.0 then the std dev is 50.0 foot.

Once you have adapted a data set like this, you can process it with the Jupyter notebook. Set `SURVEY_ID` to the name of its folder, for example `CEMVN_VSO_SW_00_ODSX_20260923_PA`.  Note that the export function will overwrite contours based on the provided `survey_id` argument, so that there is always at most one set of contours per `survey_id`.

When exporting, the new data should be visible after a few seconds. You only need to reload the web page. 

## Big Picture
### Design Decisions
- **Manual Setting of Processing Metadata**
	- Metadata needs to be provided in `.yml` file in folder with `.xyz` survey point cloud,  see above.
	- It might be possible to derive the survey metadata from the data set itself (possibly using `.gdb` or `.xml` files), but due to the heterogeneous formats I found in the `.xml` metadata files, varying signs for depth, and different CRS used, I deemed it safer to set the metadata manually.
    - Setting of processing parameters requires visual judgement and would therefore also be difficult to derive automatically.
- **Usage of Jupyter Notebook**
	- Helps to visually inspect intermediate results.
	- Enables easier reprocessing and parameter tuning. Intermediate results are not lost in case a step in the pipeline delivered an unsatisfactory result.
- **Processing Steps Using Python Exclusively**
	- Simplifies project setup by installing all dependencies of processing pipeline with single `uv sync` command.
	- Doesn't require writing/reading of intermediate files, which might be necessary when using GDAL CLI tools for processing of intermediate results. Writing of intermediate results could still be added easily though.
- **Smoothing Before Contour Polygon Generation**
	- Smoothing of contour polygons could lead to intersecting contour outlines. 
	- Methodically, the approach of smoothing before contour polygon generation is cleaner as the generated contours are valid for a generalized DEM which would not be the case when smoothing later.

### Assumptions and Limitations
- **Properties of USACE Survey Data**
	- All surveys are expected in a projected CRS with distance units (horizontal and vertical) in foot. I deemed this a valid assumption as this is the standard format for USACE eHydro surveys.
- **Potential Improvements in Processing**
	- Masking of surveyed area only by maximum distance to points leads to artifacts at borders due to extrapolation into an unsurveyed area. This could be remedied by using a border polygon for masking the survey or using a more sophisticated approach for automatically generating a mask, for example alpha shapes.
	- Small contour polygons with only a few vertices might lead to visual clutter. I have not observed any significant cases of this in the datasets I processed, but in case they appear in others this functionality could easily be added.  


### Performance Considerations
- **Avoid Expensive Intermediate File I/O**
    - Reading and writing to disk is avoided by processing everything in Python data structures.
    - Holding all data, including intermediate results, simultaneously in memory limits the size of surveys which can be processed. For the USACE eHydro datasets I experimented with this did not prove to be a limitation though.
- **Grid Resolution**
	- One of the biggest factors is the choice of the grid resolution. Choosing a grid which is too fine does not add anything in terms of quality to the final result, but it blows up space and compute requirements.
- **Processing up Until Contour Polygons in Original CRS**: 
	- The original CRS is a projected one, while the target CRS (WGS 84) is a global one. Carrying out all processing steps until the export in the original CRS has some advantages:
		- There are much fewer points to reproject. Only the vertices of the polygons need to be reprojected, not entire arrays.
		- In a non-projected CRS, many or even most of the processing steps would mathematically not make sense (even though they might produce more or less sensible results) as they assume a Cartesian coordinate system.
		- Processing the survey data in its original units makes the choice of the parameters easier to understand as they have the same units, e.g. `max_point_dist` in foot.