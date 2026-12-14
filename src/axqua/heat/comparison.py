"""Simulated water temperatures against the ones of the loggers.

The scores are per logger and over the same times: the simulated series is interpolated to the readings, so a mean, a highest and a lowest temperature are taken from the same moments on both sides.

A model has to be better than no model. The reference is the temperature of the inflow, mixed by discharge, transported through the reach without any exchange and without travel time.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def scores(simulated: pd.DataFrame, measured: pd.DataFrame, start: float,
           end: float) -> pd.DataFrame:
    """One row per logger: readings, bias, MAE and RMSE [K], and the two ranges.

    Both tables have the columns ``id``, ``seconds`` (UTC) and ``temperature``; *start* and *end* bound the readings that count. A logger without a simulated series or with fewer than three readings is left out.
    """
    rows = []
    for name, sim in simulated.groupby("id", sort=False):
        sim = sim.sort_values("seconds")
        obs = measured[(measured["id"] == name) & (measured["seconds"] >= start)
                       & (measured["seconds"] <= end)]
        obs = obs[(obs["seconds"] >= sim["seconds"].iloc[0])
                  & (obs["seconds"] <= sim["seconds"].iloc[-1])].sort_values("seconds")
        if len(obs) < 3:
            continue
        value = np.interp(obs["seconds"], sim["seconds"], sim["temperature"])
        error = value - obs["temperature"].to_numpy(float)
        rows.append({"id": name, "readings": len(obs), "bias": error.mean(),
                     "mae": np.abs(error).mean(), "rmse": float(np.sqrt((error**2).mean())),
                     "measured min": obs["temperature"].min(),
                     "measured max": obs["temperature"].max(),
                     "simulated min": value.min(), "simulated max": value.max()})
    return pd.DataFrame(rows)


def reference(inflow_seconds, temperatures: dict[int, np.ndarray],
              discharges: dict[int, np.ndarray] | None, ids) -> pd.DataFrame:
    """The inflow temperature mixed by discharge, as a simulated series of every logger in *ids*."""
    lines = sorted(temperatures)
    t = np.array([np.asarray(temperatures[k], float) for k in lines])
    if discharges and all(k in discharges for k in lines):
        q = np.array([np.asarray(discharges[k], float) for k in lines])
        total = q.sum(axis=0)
        mixed = np.where(total > 0, (q * t).sum(axis=0) / np.where(total > 0, total, 1.0),
                         t.mean(axis=0))
    else:
        mixed = t.mean(axis=0)
    seconds = np.asarray(inflow_seconds, float)
    return pd.concat([pd.DataFrame({"id": name, "seconds": seconds, "temperature": mixed})
                      for name in ids], ignore_index=True)


def summary(table: pd.DataFrame, base: pd.DataFrame | None = None) -> str:
    """One sentence: the mean scores over the loggers, and those without a model."""
    if table.empty:
        return "no logger could be compared with the simulated water temperature"
    text = (f"water temperature at {len(table)} loggers: bias {table['bias'].mean():+.2f} K, "
            f"MAE {table['mae'].mean():.2f} K, RMSE {table['rmse'].mean():.2f} K")
    if base is not None and not base.empty:
        text += f"; inflow temperature without a model: MAE {base['mae'].mean():.2f} K"
    return text


def plot(path: str | Path, simulated: pd.DataFrame, measured: pd.DataFrame,
         table: pd.DataFrame, start: float, end: float) -> Path:
    """Measured and simulated series of every logger, one small panel each."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = table["id"].tolist()
    columns = min(3, max(1, len(names)))
    rows = -(-len(names) // columns) or 1
    fig, axes = plt.subplots(rows, columns, figsize=(3.6 * columns, 2.3 * rows), sharex=True,
                             sharey=True, squeeze=False)
    for ax, name in zip(axes.flat, names):
        for data, label, style in ((measured, "measured", {"color": "0.25", "lw": 1.2}),
                                   (simulated, "simulated", {"color": "#a1234f", "lw": 1.6})):
            part = data[(data["id"] == name) & (data["seconds"] >= start)
                        & (data["seconds"] <= end)].sort_values("seconds")
            ax.plot((part["seconds"] - start) / 3600.0, part["temperature"], label=label, **style)
        row = table[table["id"] == name].iloc[0]
        ax.set_title(f"{name}   MAE {row['mae']:.2f} K, bias {row['bias']:+.2f} K", fontsize=8)
        ax.tick_params(labelsize=7)
    for ax in list(axes.flat)[len(names):]:
        ax.set_visible(False)
    axes[0][0].legend(fontsize=7, frameon=False)
    fig.supxlabel("hours after the start of the window", fontsize=8)
    fig.supylabel("water temperature [°C]", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return Path(path)
