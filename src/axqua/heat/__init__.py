"""Water temperature of a river reach: the heat exchange of a depth-averaged model.

TELEMAC-2D transports the temperature as a tracer and asks WAQTEL's thermal process for its source term. The routine TELEMAC ships for it (``calcs2d_thermic.f``) knows neither shade nor an exchange with the bed, so aXqua generates one of the same name (:mod:`axqua.solvers.telemac.heat`), whose per-node update is line for line the one of :mod:`axqua.heat.fluxes`.

* :mod:`~axqua.heat.fluxes`   - the physics, as the reference the generated routine is tested against;
* :mod:`~axqua.heat.forcing`  - weather and inflow tables, and the forcing file of a run;
* :mod:`~axqua.heat.shading`  - horizons and sky view per mesh node from a surface model.
"""
