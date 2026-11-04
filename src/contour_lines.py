import itertools
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyproj
import xarray
import xproj
import yaml
from contourpy import contour_generator
from geocube.api.core import make_geocube
from geocube.rasterize import rasterize_points_griddata
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree
from shapely import LineString, Polygon
from sqlalchemy import Column, MetaData, String, Table, create_engine, delete, inspect
from xarray import DataArray

FT_TO_M = 0.3048
"""Ratio of foot to meter"""


def read_metadata(yml_path: Path):
    """Read yml metadata associated with a xyz survey"""

    if not yml_path.is_file():
        raise FileNotFoundError(f"Required survey metadata file not found: {yml_path}")

    with open(yml_path) as f:
        metadata = yaml.load(f, Loader=yaml.SafeLoader)

    return metadata


def load_dem(base: str):
    """
    Load an XYZ bathymetric survey point cloud.
    Each line must be made up of x, y, z (depth)
    float values separated by spaces.

    Parameters
    ----------
    base : str
        Path to the folder with the dataset.
        must contain a <base>.xyz (point cloud) file
        and a <base>.yml (metadata) file.

    Returns
    -------
    pair with following type and data at indices:
    0 : GeoDataFrame
        x (easting), y (northing), depth data,
        enriched with (projected) CRS.
        NOTE: depth is in meters, whereas x, y
        are in US survey foot
    1 : dict
        metadata with CRS and processing parameters
    """

    base_path = Path(base)
    data_set_path = base_path / Path(base_path.stem)
    xyz_path = data_set_path.with_suffix(".xyz")
    yml_path = data_set_path.with_suffix(".yml")
    metadata = read_metadata(yml_path)

    df = pd.read_csv(
        xyz_path,
        sep=r"\s+",
        header=None,
        names=["x", "y", "depth"],
        dtype=float,
    )

    if df.empty:
        raise ValueError(f"No survey points found in {xyz_path}")

    df = df.replace([np.inf, -np.inf], np.nan)
    df = df.dropna(subset=["x", "y", "depth"])

    if df.empty:
        raise ValueError("No valid XYZ points remain after cleaning")

    gdf = gpd.GeoDataFrame(
        df,
        geometry=gpd.points_from_xy(df["x"], df["y"]),
        crs=pyproj.CRS.from_user_input(metadata["survey"]["crs"]),
    )
    proc_params = metadata["proc_params"]

    gdf["depth"] *= proc_params["depth_sign"] * FT_TO_M

    return gdf, proc_params


def rasterize_dem(
    dem: gpd.GeoDataFrame,
    resolution: float,
    max_point_dist: float,
):
    """
    Rasterize a XYZ DEM

    Parameters
    ----------
    dem : GeoDataFrame
        unrasterized xyz elevation model data

    resolution : float
        Resolution of the resulting grid, i.e.
        grid-cell size in the CRS's horizontal units.

    max_point_dist : float
        Maximum distance to nearest point in DEM.
        The output raster is masked outside of this radius.

    Returns
    -------
    xarray.DataArray
        Interpolated depth grid, retaining CRS coordinates and metadata.
    """

    if resolution is None:
        raise ValueError("Processing param 'resolution' must be provided.")
    if resolution <= 0:
        raise ValueError("Resolution must be positive, non-zero.")

    raster_dem = make_geocube(
        vector_data=dem,
        measurements=["depth"],
        resolution=(-resolution, resolution),
        rasterize_function=rasterize_points_griddata,
    )
    raster_dem = raster_dem.proj.assign_crs(spatial_ref=dem.crs)

    # Original survey point coordinates (projected CRS)
    points = np.column_stack((dem.geometry.x, dem.geometry.y))
    points = np.unique(points, axis=0)

    # Grid-cell centre coordinates
    xx, yy = np.meshgrid(raster_dem.x.values, raster_dem.y.values)
    grid_points = np.column_stack((xx.ravel(), yy.ravel()))

    # Distance from each grid cell to its nearest survey point
    tree = cKDTree(points)
    distances, _ = tree.query(grid_points, k=1)
    distances = distances.reshape(xx.shape)

    # Mask cells farther than the chosen threshold
    dem_masked = raster_dem.where(distances <= max_point_dist)

    return dem_masked


def smooth_dem(raster_dem: xarray.Dataset, sigma: float):
    """
    Smooth a rasterized DEM using Gaussian filter

    Parameters
    ----------
    raster_dem : xarray.Dataset
        gridded xyz elevation model data

    sigma: float
        Standard deviation of Gaussian filter,
        provided in grid cells, e.g. if resolution=5.0 (feet)
        and smooth=10.0 then the std dev is 50. feet.

    Returns
    -------
    xarray.DataArray
        Smoothed depth grid, retaining CRS coordinates and metadata.
    """

    depth = raster_dem["depth"]

    # Fill gaps temporarily for smoothing
    gaps = depth.isnull()
    values = depth.values
    fill_value = np.nanmean(values)

    fill_dem = np.where(gaps.values, fill_value, values)

    smooth_dem = gaussian_filter(fill_dem, sigma=sigma)

    # Restore the original gaps
    surface = DataArray(
        np.ma.masked_array(smooth_dem, mask=gaps.values),
        dims=depth.dims,
        coords=depth.coords,
        attrs=depth.attrs,
        name=depth.name,
    )

    result = raster_dem.copy()
    result["depth"] = surface
    return result


def contour_raster(
    raster_dem: xarray.Dataset,
    depth_levels: list[float],
):
    """
    Generate contour polygons and lines from DEM raster

    Parameters
    ----------
    raster_dem : xarray.Dataset
        gridded xyz elevation model data

    depth_levels : list[float]
        monotonically increasing list of positive values
        serving as depth values (in meters) at which
        contour geometry boundaries will be generated.

    Returns
    -------
    pair with following type and data at indices:
    0 : GeoDataFrame
        contour polygons, potentially containing
        holes. Has `depth` value which is the mean
        between the lower and upper limits
        which its geometry encompasses.
    1 : GeoDataFrame
        contour lines. Has `depth` value which is
        the limit that the respective line demarcates.
    
    The result retains the CRS of the input.
    """
    depth_level_arr = np.array(depth_levels, dtype=float)

    if len(depth_level_arr) < 2 or not np.all(np.diff(depth_level_arr) > 0):
        raise ValueError("levels must be strictly increasing.")

    cont_gen = contour_generator(
        x=raster_dem["x"].values,
        y=raster_dem["y"].values,
        z=raster_dem["depth"].values,
        line_type="Separate",
        fill_type="OuterOffset",
    )

    polygons = []
    lines = []

    # Generate filled polygons.
    for lower, upper in itertools.pairwise(depth_level_arr):
        points_list, offsets_list = cont_gen.filled(lower, upper)

        for points, offsets in zip(points_list, offsets_list):
            if points is None or offsets is None or len(offsets) < 2:
                continue

            rings = [
                points[offsets[i] : offsets[i + 1]] for i in range(len(offsets) - 1)
            ]

            polygon = Polygon(
                shell=rings[0],
                holes=rings[1:] or None,
            )

            if not polygon.is_empty:
                polygons.append(
                    {
                        "depth": (lower + upper) / 2.0,
                        "geometry": polygon,
                    }
                )

    # Generate contour lines independently.
    for depth in depth_level_arr:
        for coordinates in cont_gen.lines(float(depth)):
            line = LineString(coordinates)

            if not line.is_empty:
                lines.append(
                    {
                        "depth": float(depth),
                        "geometry": line,
                    }
                )

    polygons_gdf = gpd.GeoDataFrame(polygons, crs=raster_dem.proj.crs)

    lines_gdf = gpd.GeoDataFrame(lines, crs=raster_dem.proj.crs)

    return polygons_gdf, lines_gdf


def export_contours(
    survey_id: str,
    contour_polygons: gpd.GeoDataFrame,
    contour_lines: gpd.GeoDataFrame,
    pg_conn: str,
    schema: str = "public",
):
    """
    Export contour polygons and lines to a PostGIS DB
    Polygons are written to table `contour_polygon`,
    lines to table `contour_lines`.
    Each GeoDataFrame exported like this should have
    a `depth` component.
    The exported geometries are reprojected to WGS 84.

    Parameters
    ----------
    survey_id : str
        Identifier for the exported dataset.
        If a dataset with this identifier exists
        already it is overwritten.
    
    contour_polygons : GeoDataFrame
        Contour polygons to be exported.

    contour_lines : GeoDataFrame
        Contour lines to be exported.
    
    pg_conn : str
        Postgres connection string

    schema : str
        Database schema to export to
    """

    engine = create_engine(pg_conn)

    for data, table_name in [
        (contour_lines, "contour_lines"),
        (contour_polygons, "contour_polygons"),
    ]:
        data = data.copy()
        data.to_crs(crs="EPSG:4326", inplace=True)
        data["survey_id"] = survey_id

        table_exists = inspect(engine).has_table(
            table_name,
            schema=schema,
        )

        if not table_exists:
            data.to_postgis(
                table_name,
                engine,
                schema=schema,
                if_exists="fail",
                index=False,
            )
            continue

        table = Table(
            table_name,
            MetaData(),
            Column("survey_id", String),
            schema=schema,
        )

        # Replace survey entries transactionally
        with engine.begin() as conn:
            conn.execute(delete(table).where(table.c.survey_id == survey_id))

            data.to_postgis(
                table_name,
                engine,
                schema=schema,
                if_exists="append",
                index=False,
            )
