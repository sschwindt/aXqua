"""What shades a node of the mesh: the horizon around it and the share of the sky it sees.

The horizon is the elevation angle of the highest obstacle in a direction, from a surface model (terrain with vegetation and buildings). The direct sun reaches a node while it stands above the horizon in its direction; diffuse radiation and the longwave radiation of the sky are weighted with the sky view factor. Both are properties of the place and not of the time, so they are computed once and hold for every hour of the year. Trees are opaque in a surface model, in winter too.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua")


def read_surface(path: str | Path, bounds, *, crs_epsg: int, distance: float,
                 resolution: float):
    """The surface model around *bounds* (minx, miny, maxx, maxy): ``(z, x0, y0, cell)`` with row 0 in the north and ``x0, y0`` the center of the first cell. Cells without data are ``-inf`` (they shade nothing).

    Coarser than the file, a cell keeps the highest value in it: a mean lowers the sharp edges that shade a narrow river most.
    """
    import rasterio
    from rasterio.windows import Window, from_bounds

    minx, miny, maxx, maxy = bounds
    with rasterio.open(path) as src:
        if src.crs is not None and src.crs.to_epsg() not in (None, crs_epsg):
            raise ValueError(f"{Path(path).name} is in EPSG:{src.crs.to_epsg()}, the case in "
                             f"EPSG:{crs_epsg}: reproject the surface model")
        box = (minx - distance, miny - distance, maxx + distance, maxy + distance)
        window = from_bounds(*box, transform=src.transform)
        window = window.round_offsets().round_lengths()
        window = window.intersection(Window(0, 0, src.width, src.height))
        factor = max(int(round(resolution / abs(src.res[0]))), 1)
        rows, cols = int(window.height) // factor, int(window.width) // factor
        if rows < 1 or cols < 1:
            raise ValueError(f"{Path(path).name} does not cover the model")
        data = np.full((rows, cols), -np.inf, dtype="float32")
        strip = max(1024 // factor, 1)              # rows of the result read at a time
        for first in range(0, rows, strip):
            n = min(strip, rows - first)
            part = src.read(1, masked=True, window=Window(
                window.col_off, window.row_off + first * factor, cols * factor, n * factor))
            z = np.ma.filled(part.astype("float32"), -np.inf)
            z[~np.isfinite(z)] = -np.inf
            data[first:first + n] = z.reshape(n, factor, cols, factor).max(axis=(1, 3))
        transform = src.window_transform(window)
        cell_x, cell_y = transform.a * factor, -transform.e * factor
        x0 = transform.c + 0.5 * cell_x
        y0 = transform.f - 0.5 * cell_y
    shape = data.shape
    covered = (x0 - cell_x <= minx and x0 + shape[1] * cell_x >= maxx
               and y0 + cell_y >= maxy and y0 - shape[0] * cell_y <= miny)
    if not covered:
        log.warning("  %s does not cover the whole model: nodes outside it are not shaded",
                    Path(path).name)
    return data, x0, y0, (cell_x, cell_y)


def ray_distances(cell: float, distance: float, growth: float = 1.08) -> np.ndarray:
    """Distances along a ray: one cell apart near the node, farther apart with the distance."""
    out = [1.5 * cell]
    step = cell
    while out[-1] < distance:
        out.append(out[-1] + step)
        step = min(step * growth, max(0.05 * out[-1], cell))
    return np.asarray(out)


def horizons(x, y, z, surface, x0: float, y0: float, cell, *, distance: float = 300.0,
             sectors: int = 36) -> np.ndarray:
    """Horizon of every node [deg above the horizontal, at least 0], shape ``(nodes, sectors)``.

    Sector *k* looks to the azimuth ``k 360 / sectors`` clockwise from north (grid north of the case's reference system).
    """
    x, y, z = (np.asarray(a, dtype=float) for a in (x, y, z))
    cx, cy = cell
    rows, cols = surface.shape
    out = np.zeros((x.size, sectors))
    for k in range(sectors):
        az = 2.0 * np.pi * k / sectors
        sx, sy = np.sin(az), np.cos(az)
        best = np.zeros(x.size)
        for d in ray_distances(min(cx, cy), distance):
            col = np.rint((x + d * sx - x0) / cx).astype(int)
            row = np.rint((y0 - (y + d * sy)) / cy).astype(int)
            inside = (col >= 0) & (col < cols) & (row >= 0) & (row < rows)
            top = np.full(x.size, -np.inf)
            top[inside] = surface[row[inside], col[inside]]
            best = np.maximum(best, (top - z) / d)
        out[:, k] = np.degrees(np.arctan(best))
    return out


def lit(horizon, azimuth: float, elevation: float) -> np.ndarray:
    """Which nodes the direct sun reaches at one position of the sun [deg], with the horizon interpolated between its sectors as in the generated routine of TELEMAC."""
    horizon = np.asarray(horizon, dtype=float)
    sectors = horizon.shape[1]
    s = (float(azimuth) % 360.0) / 360.0 * sectors
    j = int(s)
    s -= j
    return elevation > (1.0 - s) * horizon[:, j % sectors] + s * horizon[:, (j + 1) % sectors]


def sky_view(horizon) -> np.ndarray:
    """Sky view factor of a horizontal surface under a uniform sky: the mean of cos2 of the horizon."""
    return np.mean(np.cos(np.radians(np.asarray(horizon, dtype=float))) ** 2, axis=1)


def write(horizon, path: str | Path, *, title: str = "# horizons generated by axqua") -> Path:
    """Write the file the generated routine reads, a row per node: sky view factor and horizons."""
    path = Path(path)
    horizon = np.asarray(horizon, dtype=float)
    with open(path, "w", encoding="ascii") as fh:
        fh.write(title + "\n")
        fh.write("# sky view factor, then the horizon [deg] per sector clockwise from north\n")
        fh.write(f"{horizon.shape[0]} {horizon.shape[1]}\n")
        np.savetxt(fh, np.column_stack([sky_view(horizon), horizon]), fmt="%.3f")
    return path
