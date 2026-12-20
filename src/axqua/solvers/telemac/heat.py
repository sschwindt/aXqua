"""Water temperature in TELEMAC-2D: the generated thermal routine and the files of a heat run.

TELEMAC-2D transports the temperature as the tracer of WAQTEL's thermal process (``WATER QUALITY PROCESS : 11``) and calls ``CALCS2D_THERMIC`` for its source term. A routine of that name in the ``FORTRAN FILE`` folder replaces the shipped one, which has neither shade nor a bed. The generated routine reads the weather from ``FORMATTED DATA FILE 1`` (:mod:`axqua.heat.forcing`) and the horizons from ``FORMATTED DATA FILE 2`` (:mod:`axqua.heat.shading`); its per-node update is line for line the one of :func:`axqua.heat.fluxes.step`, which the tests compare with a TELEMAC run on a closed basin.

What TELEMAC asks for and is easy to miss: the WAQTEL steering file has to name the geometry and the boundary conditions file, or a parallel run stops in PARTEL; the inflow nodes need the tracer code 5 in the ``.cli``; the source term is called once per time step with the state at its start, so the bed is committed when the step changes; the tracer scheme adds the source to the advected value as it is, per second and without the depth (``cvtrvf_nerd.f``), so it is divided by the new depth; and the scheme treats negative rain as evaporation, which leaves the tracer behind. For the heat of water that a porous body or the drying of thin films takes away this is wrong: on the Isar example, half an hour of it heated draining nodes to 1005 deg C. The routine takes back the concentration the scheme is about to add, ``T dt |rain| / h``. Water that a porous body returns is positive rain, which the scheme gives the value ``VALUES OF TRACERS IN THE RAIN`` (``TRAIN``); where it follows the river, the routine sets that value at every step from the last column of the forcing, before TELEMAC advects the tracers (``DIFSOU`` comes before ``CVDFTR``).
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from axqua.config import Config
from axqua.core import errors
from axqua.heat import fluxes, forcing, shading
from axqua.solvers.telemac.fortran import FIXED_FORM_LIMIT, _dbl

log = logging.getLogger("axqua")

#: The generated routine, and the marker of its lines in the listing.
ROUTINE = "calcs2d_thermic.f"
MARKER = "AXQUA HEAT"
GENERATED = "axqua-generated CALCS2D_THERMIC"

#: The variable that holds the bed temperature in the result (TELEMAC's private array 1, letter N): name and unit, 16 characters each.
BED_VARIABLE = f"{'BED TEMPERATURE':<16}{'oC':<16}"

#: The temperatures of every node over the window of ``heat.statistics_from`` (private arrays 2 to 4, letters O, R and Z): result variable and statistic. HydroBayesCal reads 15 characters of a name.
STATISTICS = {"TEMP MEAN": "mean", "TEMP MAX": "max", "TEMP MIN": "min"}

#: The results of a heat run beside the hydraulic ones: the temperature (tracer 1).
PRINTOUTS = "U,V,S,B,H,M,Q,F,T1"

#: The terms of the budget line, in the order the routine prints them.
BUDGET_TERMS = ("solar", "longwave", "latent", "sensible", "bed")


def _constants(stmt, *, albedo, emissivity, min_depth, dry_depth) -> None:
    """The constants of the heat exchange, as the 2D and the 3D routine declare them."""
    for name, value in (("HMP_SIG", fluxes.SIGMA), ("HMP_RCW", fluxes.RHO_W * fluxes.CP_W),
                        ("HMP_ALB", albedo), ("HMP_EMI", emissivity),
                        ("HMP_EML", fluxes.EMISSIVITY_LAND),
                        ("HMP_HMN", min_depth), ("HMP_HDR", dry_depth),
                        ("HMP_WB", fluxes.WIND_B), ("HMP_WC", fluxes.WIND_C),
                        ("HMP_GAM", fluxes.GAMMA_PER_P)):
        stmt(f"DOUBLE PRECISION, PARAMETER :: {name} = {_dbl(float(value))}")


def _read_forcing(stmt, unit: str) -> None:
    """Read the forcing file (:func:`axqua.heat.forcing.write`) from the Fortran unit *unit*."""
    stmt(f"  HMP_UL={unit}")
    stmt("  REWIND(HMP_UL)")
    stmt("  READ(HMP_UL,*)")
    stmt("  READ(HMP_UL,*)")
    stmt("  READ(HMP_UL,*) HMP_NT")
    stmt("  IF(HMP_NT.LT.2) THEN")
    stmt("    WRITE(LU,*) 'AXQUA HEAT: FORCING NEEDS 2 ROWS AT LEAST'")
    stmt("    CALL PLANTE(1)")
    stmt("    STOP")
    stmt("  ENDIF")
    stmt("  ALLOCATE(HMP_F(HMP_NC,HMP_NT))")
    stmt("  DO HMP_I=1,HMP_NT")
    stmt("    READ(HMP_UL,*) (HMP_F(HMP_K,HMP_I),HMP_K=1,HMP_NC)")
    stmt("  ENDDO")


def _read_horizons(stmt, comment, unit: str, points: str, mesh: str) -> None:
    """Read the sky view factor and the horizon of every node of the plan; *points* is the number of these nodes in the part of the mesh a process has, *mesh* the mesh with their global numbers."""
    comment("    horizon per node: global number order of the geometry")
    stmt(f"    HMP_UL={unit}")
    stmt("    REWIND(HMP_UL)")
    stmt("    READ(HMP_UL,*)")
    stmt("    READ(HMP_UL,*)")
    stmt("    READ(HMP_UL,*) HMP_NG,HMP_NS")
    stmt(f"    ALLOCATE(HMP_HOR(HMP_NS,{points}),HMP_ROW(HMP_NS+1))")
    stmt("    ALLOCATE(HMP_LOC(HMP_NG))")
    stmt("    HMP_LOC=0")
    stmt(f"    DO HMP_I=1,{points}")
    stmt("      IF(NCSIZE.GT.1) THEN")
    stmt(f"        HMP_LOC({mesh}%KNOLG%I(HMP_I))=HMP_I")
    stmt("      ELSE")
    stmt("        HMP_LOC(HMP_I)=HMP_I")
    stmt("      ENDIF")
    stmt("    ENDDO")
    stmt("    DO HMP_J=1,HMP_NG")
    stmt("      READ(HMP_UL,*) (HMP_ROW(HMP_K),HMP_K=1,HMP_NS+1)")
    stmt("      HMP_I=HMP_LOC(HMP_J)")
    stmt("      IF(HMP_I.GT.0) THEN")
    stmt("        HMP_SVF(HMP_I)=HMP_ROW(1)")
    stmt("        DO HMP_K=1,HMP_NS")
    stmt("          HMP_HOR(HMP_K,HMP_I)=HMP_ROW(HMP_K+1)")
    stmt("        ENDDO")
    stmt("      ENDIF")
    stmt("    ENDDO")
    stmt("    DEALLOCATE(HMP_ROW,HMP_LOC)")


def _forcing_now(stmt, cont, comment) -> None:
    """The weather at the middle of the time step, and what the fluxes of all nodes share."""
    comment("the forcing at the middle of the step, linear in time")
    stmt("HMP_TM=AT-0.5D0*DT")
    stmt("DO")
    stmt("  IF(HMP_IX.GE.HMP_NT-1) EXIT")
    stmt("  IF(HMP_TM.LT.HMP_F(1,HMP_IX+1)) EXIT")
    stmt("  HMP_IX=HMP_IX+1")
    stmt("ENDDO")
    stmt("HMP_W=(HMP_TM-HMP_F(1,HMP_IX))")
    cont("/(HMP_F(1,HMP_IX+1)-HMP_F(1,HMP_IX))")
    stmt("HMP_W=MAX(0.D0,MIN(1.D0,HMP_W))")
    stmt("DO HMP_K=2,HMP_NC")
    stmt("  HMP_V(HMP_K)=(1.D0-HMP_W)*HMP_F(HMP_K,HMP_IX)")
    cont("+HMP_W*HMP_F(HMP_K,HMP_IX+1)")
    stmt("ENDDO")
    comment("columns: time, direct, diffuse, longwave, air temperature,")
    comment("vapor pressure, wind at 2 m, pressure, deep bed temperature,")
    comment("elevation and azimuth of the sun (unwrapped over the run),")
    comment("temperature of returning water (-999: the steering file's)")
    stmt("HMP_EL=HMP_V(10)")
    stmt("HMP_AZ=MODULO(HMP_V(11),360.D0)")
    stmt("HMP_TA4=(HMP_V(5)+273.15D0)**4")
    stmt("HMP_FU=HMP_WF*HMP_WB*(1.D0+HMP_WC*HMP_V(7))")


def _surface_fluxes(stmt, cont) -> None:
    """The four fluxes through the surface of a node with the surface temperature ``HMP_TW``, as :func:`axqua.heat.fluxes.surface_fluxes`: sun, longwave, latent, sensible in ``HMP_Q(1)`` to ``HMP_Q(4)`` [W/m2]."""
    stmt("    HMP_LIT=1.D0")
    stmt("    HMP_SKY=HMP_SVF(HMP_I)")
    stmt("    IF(HMP_SHD.AND.HMP_V(2).GT.0.D0) THEN")
    stmt("      HMP_S=HMP_AZ/360.D0*DBLE(HMP_NS)")
    stmt("      HMP_J=INT(HMP_S)")
    stmt("      HMP_S=HMP_S-DBLE(HMP_J)")
    stmt("      HMP_K=MOD(HMP_J,HMP_NS)+1")
    stmt("      HMP_L=MOD(HMP_J+1,HMP_NS)+1")
    stmt("      IF(HMP_EL.LE.(1.D0-HMP_S)*HMP_HOR(HMP_K,HMP_I)")
    cont("+HMP_S*HMP_HOR(HMP_L,HMP_I)) HMP_LIT=0.D0")
    stmt("    ENDIF")
    stmt("    HMP_Q(1)=(1.D0-HMP_ALB)*(HMP_V(2)*HMP_LIT+HMP_V(3)*HMP_SKY)")
    stmt("    HMP_LW=HMP_SKY*HMP_V(4)+(1.D0-HMP_SKY)*HMP_EML*HMP_SIG*")
    cont("HMP_TA4")
    stmt("    HMP_Q(2)=HMP_EMI*(HMP_LW-HMP_SIG*(HMP_TW+273.15D0)**4)")
    stmt("    HMP_ES=6.108D0*EXP(17.27D0*HMP_TW/(HMP_TW+237.3D0))")
    stmt("    HMP_Q(3)=-HMP_FU*(HMP_ES-HMP_V(6))")
    stmt("    HMP_Q(4)=-HMP_FU*HMP_GAM*HMP_V(8)*(HMP_TW-HMP_V(5))")


def routine_text(*, albedo, emissivity, wind_factor, min_depth, bed, shaded,
                 bed_start=None, dry_depth=0.001, statistics_from=None, members=None,
                 loggers=(), series_step=600.0, end=None) -> str:
    """The text of ``calcs2d_thermic.f``. With *statistics_from* [s], the routine also takes the mean, the highest and the lowest temperature of every node from that time on, while it is wet (:data:`STATISTICS`).

    *bed* is ``(thickness, density, heat capacity, diffusivity)`` or None, *bed_start* its temperature at the start (None: that of the water above it). The wind factor and the diffusivity are assigned and not declared as parameters, so that HydroBayesCal can replace them (``f.HMP_WF``, ``f.HMP_ALS``).

    *members* ``[(wind factor, diffusivity), ...]`` makes the routine of a run that computes several parameter sets (:mod:`axqua.solvers.telemac.heat_ensemble`): tracer *m* is the temperature of set *m*, with a bed of its own. The fields of the result (bed, statistics) and the energy budget are those of set 1. For the nodes *loggers* (global numbers from 1) the listing gets the temperature of every set every *series_step* seconds and, at every listing printout and at the time *end*, their statistics.
    """
    ens = members is not None
    trac = "HMP_M" if ens else "IND_T"
    one = "HMP_I,HMP_M" if ens else "HMP_I"
    body: list[str] = []
    def emit(prefix: str, text: str) -> None:
        line = prefix + text
        if len(line) > FIXED_FORM_LIMIT:
            raise ValueError(f"generated Fortran line exceeds 72 columns: {line!r}")
        body.append(line)

    def stmt(text: str) -> None:
        emit("      ", text)

    def cont(text: str) -> None:
        emit("     &  ", text)

    def comment(text: str = "") -> None:
        emit("!", f"     {text}" if text else "")

    comment(GENERATED + " (replaces WAQTEL's routine)")
    comment("  solar (shaded), longwave, latent, sensible and bed heat;")
    comment("  the update of a node is the one of axqua.heat.fluxes.step")
    body.append("      SUBROUTINE CALCS2D_THERMIC")
    body.append("     & (NPOIN,TN,TEXP,HPROP,PATMOS)")
    stmt("USE BIEF")
    stmt("USE DECLARATIONS_TELEMAC2D, ONLY: DT,LT,AT,ENTET,T2D_FILES,")
    cont("T2DFO1,T2DFO2,PRIVE,VOLU2D,MESH,H,RAIN,PLUIE,TRAIN")
    stmt("USE DECLARATIONS_WAQTEL, ONLY: IND_T")
    stmt("USE INTERFACE_PARALLEL, ONLY : P_SUM")
    stmt("USE DECLARATIONS_SPECIAL")
    stmt("IMPLICIT NONE")
    stmt("INTEGER, INTENT(IN)           :: NPOIN")
    stmt("TYPE(BIEF_OBJ), INTENT(IN)    :: TN,HPROP,PATMOS")
    stmt("TYPE(BIEF_OBJ), INTENT(INOUT) :: TEXP")
    stmt(f"LOGICAL, PARAMETER :: HMP_BED = {'.TRUE.' if bed else '.FALSE.'}")
    stmt(f"LOGICAL, PARAMETER :: HMP_SHD = {'.TRUE.' if shaded else '.FALSE.'}")
    _constants(stmt, albedo=albedo, emissivity=emissivity, min_depth=min_depth,
               dry_depth=dry_depth)
    # assigned at run time, so that HydroBayesCal can replace them (f.HMP_...)
    stmt("DOUBLE PRECISION HMP_WF,HMP_ALS")
    th, rho, cp, alpha = bed if bed else (1.0, 1.0, 1.0, 0.0)
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_H2 = {_dbl(float(th))}")
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_RCS = {_dbl(float(rho) * float(cp))}")
    stmt(f"INTEGER, PARAMETER :: HMP_NC = {len(forcing.COLUMNS)}")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_F(:,:)")
    shape = "(:,:)" if ens else "(:)"
    stmt(f"DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_B0{shape},HMP_B1{shape}")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_SVF(:),HMP_HOR(:,:)")
    if statistics_from is not None:
        stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_ST(:),HMP_SM(:)")
        stmt("LOGICAL HMP_NEW")
    if ens:
        stmt(f"INTEGER, PARAMETER :: HMP_NM = {len(members)}")
        stmt(f"INTEGER, PARAMETER :: HMP_NL = {len(loggers)}")
        stmt("DOUBLE PRECISION, SAVE :: HMP_WFM(HMP_NM),HMP_ALM(HMP_NM)")
        stmt("DOUBLE PRECISION, SAVE :: HMP_KBM(HMP_NM)")
        stmt("DOUBLE PRECISION, SAVE :: HMP_OS(4,HMP_NL,HMP_NM) = 0.D0")
        stmt("DOUBLE PRECISION, SAVE :: HMP_OW(HMP_NL),HMP_NXT = 0.D0")
        stmt("INTEGER, SAVE :: HMP_OI(HMP_NL) = 0")
        stmt("DOUBLE PRECISION HMP_OT(HMP_NM),HMP_O4(4)")
        stmt("INTEGER HMP_M")
        stmt("LOGICAL HMP_STEP")
    stmt("DOUBLE PRECISION, ALLOCATABLE :: HMP_ROW(:)")
    stmt("INTEGER, ALLOCATABLE :: HMP_LOC(:)")
    stmt("LOGICAL, SAVE :: HMP_DEJA = .FALSE.")
    stmt("INTEGER, SAVE :: HMP_LT = -1, HMP_LTP = -1, HMP_IX = 1")
    stmt("INTEGER, SAVE :: HMP_NT = 0, HMP_NS = 0")
    stmt("DOUBLE PRECISION, SAVE :: HMP_EN(5) = 0.D0")
    stmt("INTEGER HMP_I,HMP_J,HMP_K,HMP_L,HMP_NG,HMP_UL")
    stmt("DOUBLE PRECISION HMP_TM,HMP_W,HMP_V(HMP_NC),HMP_TW,HMP_Q(5),HMP_H")
    stmt("DOUBLE PRECISION HMP_KB,HMP_LIT,HMP_SKY,HMP_FU,HMP_ES,HMP_TA4")
    stmt("DOUBLE PRECISION HMP_AZ,HMP_EL,HMP_S,HMP_LW,HMP_E(5),HMP_X")
    stmt(f"HMP_WF = {_dbl(float(wind_factor))}")
    stmt(f"HMP_ALS = {_dbl(float(alpha))}")
    stmt("HMP_KB = HMP_RCS*HMP_ALS/(0.5D0*HMP_H2)")
    comment()
    comment("first call: the forcing, the horizons, the bed")
    stmt("IF(.NOT.HMP_DEJA) THEN")
    _read_forcing(stmt, "T2D_FILES(T2DFO1)%LU")
    if ens:
        stmt("  ALLOCATE(HMP_B0(NPOIN,HMP_NM),HMP_B1(NPOIN,HMP_NM))")
        stmt("  ALLOCATE(HMP_SVF(NPOIN))")
        for m, (wind, diffusivity) in enumerate(members, 1):
            stmt(f"  HMP_WFM({m})={_dbl(float(wind))}")
            stmt(f"  HMP_ALM({m})={_dbl(float(diffusivity))}")
        stmt("  HMP_KBM=HMP_RCS*HMP_ALM/(0.5D0*HMP_H2)")
        for k, node in enumerate(loggers, 1):
            stmt(f"  HMP_OI({k})={int(node)}")
        comment("  global to local numbers; a node at an interface of the parts")
        comment("  of a parallel run counts in each of them")
        stmt("  DO HMP_K=1,HMP_NL")
        stmt("    HMP_L=HMP_OI(HMP_K)")
        stmt("    IF(NCSIZE.GT.1) THEN")
        stmt("      HMP_OI(HMP_K)=0")
        stmt("      DO HMP_I=1,NPOIN")
        stmt("        IF(MESH%KNOLG%I(HMP_I).EQ.HMP_L) HMP_OI(HMP_K)=HMP_I")
        stmt("      ENDDO")
        stmt("    ENDIF")
        stmt("    HMP_OW(HMP_K)=0.D0")
        stmt("    IF(HMP_OI(HMP_K).GT.0) HMP_OW(HMP_K)=1.D0")
        stmt("    IF(NCSIZE.GT.1) HMP_OW(HMP_K)=P_SUM(HMP_OW(HMP_K))")
        stmt("  ENDDO")
        stmt("  DO HMP_M=1,HMP_NM")
    else:
        stmt("  ALLOCATE(HMP_B0(NPOIN),HMP_B1(NPOIN),HMP_SVF(NPOIN))")
    stmt("  DO HMP_I=1,NPOIN")
    if bed_start is None:
        stmt(f"    HMP_B0({one})=TN%ADR({trac})%P%R(HMP_I)")
    else:
        stmt(f"    HMP_B0({one})={_dbl(float(bed_start))}")
    stmt(f"    HMP_B1({one})=HMP_B0({one})")
    stmt("    HMP_SVF(HMP_I)=1.D0")
    stmt("  ENDDO")
    if ens:
        stmt("  ENDDO")
    if statistics_from is not None:
        stmt("  ALLOCATE(HMP_ST(NPOIN),HMP_SM(NPOIN))")
        stmt("  HMP_ST=0.D0")
        stmt("  HMP_SM=0.D0")
    stmt("  IF(HMP_SHD) THEN")
    _read_horizons(stmt, comment, "T2D_FILES(T2DFO2)%LU", "NPOIN", "MESH")
    stmt("  ENDIF")
    stmt("  HMP_DEJA=.TRUE.")
    stmt("  WRITE(LU,*) 'AXQUA HEAT: ',HMP_NT,' FORCING ROWS, ',HMP_NS,")
    cont("' HORIZON SECTORS'")
    stmt("ENDIF")
    comment()
    if statistics_from is not None:
        stmt("HMP_NEW=LT.NE.HMP_LT.AND.AT-0.5D0*DT.GE."
             + _dbl(float(statistics_from)))
    if ens:
        stmt("HMP_STEP=LT.NE.HMP_LT")
    comment("commit the bed of the step before, once per step")
    stmt("IF(LT.NE.HMP_LT) THEN")
    stmt("  IF(HMP_LT.GE.0) HMP_B0=HMP_B1")
    stmt("  HMP_LT=LT")
    stmt("ENDIF")
    comment()
    _forcing_now(stmt, cont, comment)
    stmt("HMP_E=0.D0")
    comment("water a porous body returns follows the river: it is rain")
    comment("with this temperature, which the advection of the step takes")
    stmt(f"IF(HMP_V({forcing.COLUMNS.index('t_return') + 1}).GT.-900.D0) THEN")
    if ens:
        stmt("  DO HMP_M=1,HMP_NM")
        stmt(f"    TRAIN(HMP_M)=HMP_V({forcing.COLUMNS.index('t_return') + 1})")
        stmt("  ENDDO")
    else:
        stmt(f"  TRAIN(IND_T)=HMP_V({forcing.COLUMNS.index('t_return') + 1})")
    stmt("ENDIF")
    if ens:
        # one loop over the sets around the one over the nodes of the single run
        stmt("DO HMP_M=1,HMP_NM")
        stmt("HMP_KB=HMP_KBM(HMP_M)")
        stmt("HMP_FU=HMP_WFM(HMP_M)*HMP_WB*(1.D0+HMP_WC*HMP_V(7))")
    stmt("DO HMP_I=1,NPOIN")
    stmt("  HMP_H=H%R(HMP_I)")
    comment("  water taken away (negative rain) takes its heat with it: the")
    comment("  scheme is about to concentrate what stays, which is undone")
    stmt("  IF(RAIN) THEN")
    stmt("    IF(PLUIE%R(HMP_I).LT.0.D0)")
    cont(f"TEXP%ADR({trac})%P%R(HMP_I)=TEXP%ADR({trac})%P%R(HMP_I)")
    cont(f"+PLUIE%R(HMP_I)*TN%ADR({trac})%P%R(HMP_I)/MAX(HMP_H,1.D-4)")
    stmt("  ENDIF")
    stmt(f"  HMP_B1({one})=HMP_B0({one})")
    stmt("  HMP_Q(5)=0.D0")
    stmt("  IF(HMP_H.GT.HMP_HDR) THEN")
    stmt(f"    HMP_TW=TN%ADR({trac})%P%R(HMP_I)")
    if statistics_from is not None:
        comment("    mean, highest and lowest temperature of the node")
        stmt("    IF(HMP_NEW.AND.HMP_M.EQ.1) THEN" if ens else "    IF(HMP_NEW) THEN")
        stmt("      IF(HMP_ST(HMP_I).LE.0.D0) THEN")
        stmt("        PRIVE%ADR(3)%P%R(HMP_I)=HMP_TW")
        stmt("        PRIVE%ADR(4)%P%R(HMP_I)=HMP_TW")
        stmt("      ENDIF")
        stmt("      HMP_ST(HMP_I)=HMP_ST(HMP_I)+DT")
        stmt("      HMP_SM(HMP_I)=HMP_SM(HMP_I)+DT*HMP_TW")
        stmt("      PRIVE%ADR(2)%P%R(HMP_I)=HMP_SM(HMP_I)/HMP_ST(HMP_I)")
        stmt("      PRIVE%ADR(3)%P%R(HMP_I)=")
        cont("MAX(PRIVE%ADR(3)%P%R(HMP_I),HMP_TW)")
        stmt("      PRIVE%ADR(4)%P%R(HMP_I)=")
        cont("MIN(PRIVE%ADR(4)%P%R(HMP_I),HMP_TW)")
        stmt("    ENDIF")
    _surface_fluxes(stmt, cont)
    stmt(f"    IF(HMP_BED) HMP_Q(5)=HMP_KB*(HMP_B0({one})-HMP_TW)")
    comment("    share of the fluxes that enters water of this depth")
    stmt("    HMP_X=HMP_H/MAX(HMP_H,HMP_HMN)")
    stmt("    DO HMP_K=1,5")
    stmt("      HMP_Q(HMP_K)=HMP_X*HMP_Q(HMP_K)")
    stmt("    ENDDO")
    stmt(f"    TEXP%ADR({trac})%P%R(HMP_I)=TEXP%ADR({trac})%P%R(HMP_I)")
    cont("+(HMP_Q(1)+HMP_Q(2)+HMP_Q(3)+HMP_Q(4)+HMP_Q(5))")
    cont("/(HMP_RCW*HMP_H)")
    if ens:
        stmt("    IF(HMP_M.EQ.1) THEN")
    stmt("    DO HMP_K=1,5")
    stmt("      HMP_E(HMP_K)=HMP_E(HMP_K)+HMP_Q(HMP_K)*VOLU2D%R(HMP_I)*DT")
    stmt("    ENDDO")
    if ens:
        stmt("    ENDIF")
    stmt("  ENDIF")
    stmt("  IF(HMP_BED) THEN")
    if ens:
        stmt(f"    HMP_B1({one})=HMP_B0({one})")
        cont("-DT*HMP_Q(5)/(HMP_RCS*HMP_H2)")
    else:
        stmt(f"    HMP_B1({one})=HMP_B0({one})-DT*HMP_Q(5)/(HMP_RCS*HMP_H2)")
    if ens:
        stmt("    IF(HMP_V(9).GT.-900.D0)")
        cont(f"HMP_B1({one})=HMP_B1({one})")
    else:
        stmt(f"    IF(HMP_V(9).GT.-900.D0) HMP_B1({one})=HMP_B1({one})")
    cont(f"+DT*HMP_KB*(HMP_V(9)-HMP_B0({one}))/(HMP_RCS*HMP_H2)")
    stmt(("    IF(HMP_M.EQ.1) " if ens else "    ")
         + f"PRIVE%ADR(1)%P%R(HMP_I)=HMP_B1({one})")
    stmt("  ENDIF")
    stmt("ENDDO")
    if ens:
        stmt("ENDDO")
        _logger_lines(stmt, cont, comment, series_step, end, statistics_from is not None,
                      dry_depth="HMP_HDR")
    comment()
    comment("energy through the surface and the bed so far [J], per term")
    stmt("IF(LT.NE.HMP_LTP) THEN")
    stmt("  HMP_LTP=LT")
    stmt("  HMP_EN=HMP_EN+HMP_E")
    stmt("  IF(ENTET) THEN")
    stmt("    HMP_E=HMP_EN")
    stmt("    IF(NCSIZE.GT.1) THEN")
    stmt("      DO HMP_K=1,5")
    stmt("        HMP_E(HMP_K)=P_SUM(HMP_E(HMP_K))")
    stmt("      ENDDO")
    stmt("    ENDIF")
    stmt(f"    WRITE(LU,'(A,6(1X,ES15.7))') '{MARKER} BUDGET',AT,HMP_E")
    stmt("  ENDIF")
    stmt("ENDIF")
    stmt("RETURN")
    stmt("END")
    return "\n".join(body) + "\n"


def _logger_lines(stmt, cont, comment, series_step, end, statistics, *, dry_depth) -> None:
    """What the routine of several sets writes into the listing for the loggers.

    The temperatures are those at the start of the step, as in the statistics of the single run, so their time is ``AT - DT``.
    """
    comment()
    comment("the loggers: series and statistics of every set")
    stmt("IF(HMP_STEP) THEN")
    if statistics:
        stmt("  IF(HMP_NEW) THEN")
        stmt("    DO HMP_K=1,HMP_NL")
        stmt("      HMP_I=HMP_OI(HMP_K)")
        stmt("      IF(HMP_I.GT.0) THEN")
        stmt(f"        IF(H%R(HMP_I).GT.{dry_depth}) THEN")
        stmt("          DO HMP_M=1,HMP_NM")
        stmt("            HMP_TW=TN%ADR(HMP_M)%P%R(HMP_I)")
        stmt("            IF(HMP_OS(1,HMP_K,HMP_M).LE.0.D0) THEN")
        stmt("              HMP_OS(3,HMP_K,HMP_M)=HMP_TW")
        stmt("              HMP_OS(4,HMP_K,HMP_M)=HMP_TW")
        stmt("            ENDIF")
        stmt("            HMP_OS(1,HMP_K,HMP_M)=HMP_OS(1,HMP_K,HMP_M)+DT")
        stmt("            HMP_OS(2,HMP_K,HMP_M)=HMP_OS(2,HMP_K,HMP_M)")
        cont("+DT*HMP_TW")
        stmt("            HMP_OS(3,HMP_K,HMP_M)=")
        cont("MAX(HMP_OS(3,HMP_K,HMP_M),HMP_TW)")
        stmt("            HMP_OS(4,HMP_K,HMP_M)=")
        cont("MIN(HMP_OS(4,HMP_K,HMP_M),HMP_TW)")
        stmt("          ENDDO")
        stmt("        ENDIF")
        stmt("      ENDIF")
        stmt("    ENDDO")
        stmt("  ENDIF")
    stmt("  IF(AT-DT.GE.HMP_NXT-1.D-6) THEN")
    stmt(f"    HMP_NXT=HMP_NXT+{_dbl(float(series_step))}")
    stmt("    DO HMP_K=1,HMP_NL")
    stmt("      DO HMP_M=1,HMP_NM")
    stmt("        HMP_OT(HMP_M)=0.D0")
    stmt("        IF(HMP_OI(HMP_K).GT.0)")
    cont("HMP_OT(HMP_M)=TN%ADR(HMP_M)%P%R(HMP_OI(HMP_K))")
    stmt("        IF(NCSIZE.GT.1) HMP_OT(HMP_M)=P_SUM(HMP_OT(HMP_M))")
    stmt("        HMP_OT(HMP_M)=HMP_OT(HMP_M)/MAX(HMP_OW(HMP_K),1.D0)")
    stmt("      ENDDO")
    stmt("      IF(IPID.EQ.0) WRITE(LU,'(A,F12.3,I5,999(1X,F10.5))')")
    cont(f"'{MARKER} SERIES',AT-DT,HMP_K,(HMP_OT(HMP_M),HMP_M=1,HMP_NM)")
    stmt("    ENDDO")
    stmt("  ENDIF")
    if statistics:
        last = "" if end is None else f".OR.AT.GE.{_dbl(float(end) - 1e-3)}"
        stmt("  IF(ENTET" + last + ") THEN")
        stmt("    DO HMP_M=1,HMP_NM")
        stmt("      DO HMP_K=1,HMP_NL")
        stmt("        DO HMP_L=1,4")
        stmt("          HMP_O4(HMP_L)=HMP_OS(HMP_L,HMP_K,HMP_M)")
        stmt("          IF(NCSIZE.GT.1) HMP_O4(HMP_L)=P_SUM(HMP_O4(HMP_L))")
        stmt("          HMP_O4(HMP_L)=HMP_O4(HMP_L)/MAX(HMP_OW(HMP_K),1.D0)")
        stmt("        ENDDO")
        stmt("        IF(IPID.EQ.0.AND.HMP_O4(1).GT.0.D0)")
        cont("WRITE(LU,'(A,F12.3,2I5,3(1X,F10.5))')")
        cont(f"'{MARKER} LOGGER',AT,HMP_M,HMP_K,HMP_O4(2)/HMP_O4(1),")
        cont("HMP_O4(3),HMP_O4(4)")
        stmt("      ENDDO")
        stmt("    ENDDO")
        stmt("  ENDIF")
    stmt("ENDIF")


def routine_path(cfg: Config) -> Path:
    return Path(cfg.model_path(cfg.user_fortran_dir)) / ROUTINE


def remove_routine(cfg: Config) -> None:
    """Remove a generated routine that the case no longer asks for."""
    path = routine_path(cfg)
    if path.exists() and GENERATED in path.read_text(encoding="ascii", errors="replace")[:200]:
        path.unlink()


def location(cfg: Config, x: float, y: float) -> tuple[float, float]:
    """Latitude and longitude of a point of the case."""
    from pyproj import Transformer

    lon, lat = Transformer.from_crs(cfg.crs_epsg, 4326, always_xy=True).transform(x, y)
    return float(lat), float(lon)


def write_horizons(cfg: Config, x, y, z) -> Path | None:
    """The horizon file of the case, or None without a surface model.

    Computing it takes seconds to minutes, so a file that is newer than the geometry and the surface model and has the case's directions is kept.
    """
    h = cfg.heat
    if h.surface_model is None:
        return None
    path = cfg.model_path(cfg.heat_horizon_file)
    stamp = f"# {Path(h.surface_model).name} {h.shade_distance:g} {h.shade_resolution:g}"
    sources = [Path(h.surface_model), Path(cfg.model_path(cfg.geometry_slf))]
    if path.exists() and all(path.stat().st_mtime > s.stat().st_mtime for s in sources):
        with open(path, encoding="ascii") as fh:
            first, _, size = fh.readline(), fh.readline(), fh.readline().split()
        if first.strip() == stamp and size == [str(len(x)), str(int(h.shade_sectors))]:
            log.info("  horizons: kept %s", path.name)
            return path
    bounds = (float(np.min(x)), float(np.min(y)), float(np.max(x)), float(np.max(y)))
    surface, x0, y0, cell = shading.read_surface(
        h.surface_model, bounds, crs_epsg=cfg.crs_epsg, distance=float(h.shade_distance),
        resolution=float(h.shade_resolution))
    horizon = shading.horizons(x, y, z, surface, x0, y0, cell,
                               distance=float(h.shade_distance), sectors=int(h.shade_sectors))
    sky = shading.sky_view(horizon)
    log.info("  horizons of %d nodes in %d directions: sky view %.2f (5 %% below %.2f)",
             len(x), int(h.shade_sectors), float(np.mean(sky)), float(np.percentile(sky, 5)))
    return shading.write(horizon, path, title=stamp)


def statistics_window(cfg: Config, duration: float) -> float | None:
    """The time of the run [s] from which its temperature statistics are taken, or None."""
    if cfg.heat.statistics_from is None:
        return None
    start = 3600.0 * float(cfg.heat.statistics_from)
    if start >= duration:
        from axqua.core.errors import ConfigError

        raise ConfigError(
            f"heat.statistics_from is {cfg.heat.statistics_from:g} h after the start, and the "
            f"hydrograph ends after {duration / 3600.0:g} h",
            subject="heat.statistics_from",
            remedy="Give an earlier time, or a longer hydrograph.")
    return start


def write_weather(cfg: Config, inflow, duration: float) -> SimpleNamespace:
    """Write the weather over the run and, with a surface model, the horizon of every node of the plan, which the generated routines of the 2D and of the 3D run read. Returns ``weather`` (the table as it was read), ``frame`` (what was written), ``shaded``, ``start`` (seconds since 1970, UTC) and ``returning`` (the temperature at the start of water a porous body returns, where it follows the river)."""
    from axqua.core import selafin

    h = cfg.heat
    if inflow.temperatures is None or inflow.origin is None:
        raise ValueError("a heat run needs dates and water temperatures in boundaries.inflow "
                         f"({Path(cfg.boundaries.inflow).name})")
    geometry = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    x, y = np.asarray(geometry["x"], float), np.asarray(geometry["y"], float)
    z = np.asarray(geometry["values"].get("BOTTOM"), float)
    lat, lon = location(cfg, float(np.mean(x)), float(np.mean(y)))
    start = inflow.origin.timestamp() - 3600.0 * float(h.inflow_utc_offset)
    try:
        weather = forcing.read_weather(h.weather, utc_offset=float(h.weather_utc_offset))
        for note in weather.notes:
            log.info("  weather: %s", note)
        frame = forcing.build(weather, start=start, duration=duration, lat=lat, lon=lon,
                              wind_height=float(h.wind_height), t_deep=h.bed_deep_temperature,
                              step=float(h.forcing_step))
    except ValueError as exc:
        # not the hydrograph's fault, which is what the caller would otherwise report
        raise errors.ConfigError(
            str(exc), subject="heat.weather",
            remedy="Check the table named in heat.weather: its time column, its clock "
                   "(heat.weather_utc_offset) and that it covers the dates of "
                   "boundaries.inflow.") from exc
    returning = None
    if h.groundwater_from_river:
        seconds, river = river_temperature(inflow)
        frame["t_return"] = forcing.river_mean(seconds, river, frame["time_s"].to_numpy(),
                                               3600.0 * float(h.groundwater_window))
        returning = float(frame["t_return"].iloc[0])
        log.info("  returning water: mean river temperature of the last %g h, %.2f to %.2f "
                 "deg C", float(h.groundwater_window), frame["t_return"].min(),
                 frame["t_return"].max())
    forcing.write(frame, cfg.model_path(cfg.heat_forcing_file))
    log.info("  heat forcing: %d rows from %s UTC at %.3f N %.3f E; air %.1f to %.1f deg C, "
             "radiation up to %.0f W/m2", len(frame),
             np.datetime_as_string(np.datetime64(int(start), "s"), unit="m"), lat, lon,
             frame["t_air"].min(), frame["t_air"].max(),
             (frame["direct"] + frame["diffuse"]).max())
    try:
        horizons = write_horizons(cfg, x, y, z)
    except ValueError as exc:
        raise errors.ConfigError(
            str(exc), subject="heat.surface_model",
            remedy=f"Check the raster named in heat.surface_model: EPSG:{cfg.crs_epsg} like "
                   "the case, and covering the model.") from exc
    return SimpleNamespace(weather=weather, frame=frame, shaded=horizons is not None, start=start,
                           returning=returning)


def prepare(cfg: Config, inflow, duration: float, *, n_sources: int = 0,
            ensemble=None) -> dict:
    """Write the files of a heat run; returns what the steering file needs. *ensemble* (:class:`axqua.solvers.telemac.heat_ensemble.Ensemble`) makes it a run with several parameter sets.

    *inflow* is the series of :func:`axqua.hydraulics.read_line_series` with temperatures; its first time stamp is the start of the run.
    """
    h = cfg.heat
    written = write_weather(cfg, inflow, duration)
    folder = Path(cfg.model_path(cfg.user_fortran_dir))
    folder.mkdir(parents=True, exist_ok=True)
    several = {} if ensemble is None else {
        "members": ensemble.members(cfg), "loggers": [int(n) + 1 for n in ensemble.nodes],
        "series_step": ensemble.series_step, "end": duration}
    routine_path(cfg).write_text(routine_text(
        albedo=h.albedo, emissivity=h.emissivity, wind_factor=h.wind_factor,
        min_depth=h.min_depth, bed=h.bed, shaded=written.shaded,
        bed_start=h.bed_initial_temperature,
        statistics_from=statistics_window(cfg, duration), **several), encoding="ascii")
    cfg.model_path(cfg.waqtel_cas).write_text("\n".join([
        "/ WAQTEL steering file generated by axqua: the heat exchange is in",
        f"/ {cfg.user_fortran_dir}/{ROUTINE}",
        "WAQ CASE TITLE : 'water temperature'",
        # without these two, PARTEL stops a parallel run
        f"GEOMETRY FILE : {cfg.geometry_slf}",
        f"BOUNDARY CONDITIONS FILE : {cfg.boundary_cli}",
        f"WATER DENSITY : {fluxes.RHO_W:g}",
    ]) + "\n", encoding="ascii")
    initial = initial_temperature(cfg, inflow)
    return {"block": steering_block(cfg, initial, written.shaded, n_sources,
                                    ensemble=ensemble, returning=written.returning),
            "printouts": (PRINTOUTS + (",N" if h.bed_exchange else "")
                          + (",O,R,Z" if h.statistics_from is not None else "")),
            "initial_temperature": initial, "forcing": written.frame, "start": written.start}


def initial_temperature(cfg: Config, inflow) -> float:
    """The water temperature at the start [deg C]: ``heat.initial_temperature``, otherwise the mean of the inflow lines at the start, weighted by their discharges."""
    if cfg.heat.initial_temperature is not None:
        return float(cfg.heat.initial_temperature)
    first = [float(series[0]) for series in inflow.temperatures.values()]
    weights = [float(inflow.lines[i][0]) for i in inflow.temperatures] if inflow.lines else None
    return (float(np.average(first, weights=weights)) if weights and sum(weights) > 0
            else float(np.mean(first)))


def river_temperature(inflow) -> tuple[np.ndarray, np.ndarray]:
    """Times [s] and temperature of the river where it enters the model: the inflow temperatures weighted by the discharge of their lines, or their mean where the table has one discharge for the reach."""
    temperatures = np.array([np.asarray(t, dtype=float) for t in inflow.temperatures.values()])
    if inflow.lines:
        weights = np.array([np.asarray(inflow.lines[i], dtype=float) for i in inflow.temperatures])
        total = weights.sum(axis=0)
        if np.all(total > 0.0):
            return np.asarray(inflow.times_s, dtype=float), (weights * temperatures).sum(axis=0) / total
    return np.asarray(inflow.times_s, dtype=float), temperatures.mean(axis=0)


def steering_block(cfg: Config, initial: float, shaded: bool,
                   n_sources: int = 0, ensemble=None, returning: float | None = None) -> list[str]:
    """The keywords of the temperature in the unsteady steering file. *n_sources* is the number of source regions (an exchange with a porous body that is not in fortran mode). *returning* is the temperature of the returning water at the start where it follows the river (the routine sets it at every step)."""
    h = cfg.heat
    n = 1 if ensemble is None else len(ensemble.sets)
    tracers = []
    if n > 1:
        # WAQTEL takes the tracer of this name for its temperature, so it is tracer 1
        names = ["TEMPERATURE", *(f"TEMPERATURE {m}" for m in range(2, n + 1))]
        tracers = [f"NUMBER OF TRACERS : {n}",
                   f"MAXIMUM NUMBER OF TRACERS : {max(20, n + 1)}", "NAMES OF TRACERS :",
                   *(f"'{name:<16}{'oC':<16}'" + ("" if name == names[-1] else ";")
                     for name in names)]
    lines = ["/", "/ WATER TEMPERATURE (WAQTEL's thermal process, the routine is aXqua's)",
             *tracers,
             # the routine undoes what this scheme does to withdrawn water
             *_values("SCHEME FOR ADVECTION OF TRACERS", ["14"] * n),
             "COUPLING WITH : 'WAQTEL'",
             "WATER QUALITY PROCESS : 11",
             f"WAQTEL STEERING FILE : {cfg.waqtel_cas}",
             f"FORMATTED DATA FILE 1 : {cfg.heat_forcing_file}",
             *_values("INITIAL VALUES OF TRACERS", [f"{initial:.4f}"] * n)]
    if shaded:
        lines.append(f"FORMATTED DATA FILE 2 : {cfg.heat_horizon_file}")
    if h.statistics_from is not None:
        names = [BED_VARIABLE, *(f"{name:<16}{'oC':<16}" for name in STATISTICS)]
        lines += ["NUMBER OF PRIVATE ARRAYS : 4", "NAMES OF PRIVATE VARIABLES :",
                  *(f"'{name}'" + ("" if name == names[-1] else ";") for name in names)]
    elif h.bed_exchange:
        lines += ["NUMBER OF PRIVATE ARRAYS : 1", f"NAMES OF PRIVATE VARIABLES : '{BED_VARIABLE}'"]
    if h.groundwater_from_river:
        if returning is not None:
            lines += _values("VALUES OF TRACERS IN THE RAIN", [f"{returning:.4f}"] * n)
    elif ensemble is not None:
        groundwater = ensemble.groundwater(cfg)
        if groundwater is not None and n_sources:
            # all the tracers (sets) of source 1, then those of source 2, as TELEMAC reads them
            lines += _values("VALUES OF THE TRACERS AT THE SOURCES",
                             [f"{v:.3f}" for _ in range(n_sources) for v in groundwater])
        elif (groundwater is not None and cfg.gain_lose.active
              and cfg.gain_lose.implementation == "fortran"):
            lines += _values("VALUES OF TRACERS IN THE RAIN", [f"{v:.4f}" for v in groundwater])
    elif h.groundwater_temperature is not None:
        # the water a porous body returns: rain in fortran mode, sources in region mode
        if cfg.gain_lose.active and cfg.gain_lose.implementation == "fortran":
            lines.append(f"VALUES OF TRACERS IN THE RAIN : {float(h.groundwater_temperature):.4f}")
        elif n_sources:
            # a withdrawing region takes the local temperature whatever stands here
            lines.append("VALUES OF THE TRACERS AT THE SOURCES : "
                         + ";".join([f"{float(h.groundwater_temperature):.3f}"] * n_sources))
    return lines


def _values(keyword: str, values: list[str]) -> list[str]:
    """A keyword with one value per tracer, in lines of at most 72 columns."""
    lines, line = [], f"{keyword} : "
    for k, value in enumerate(values):
        item = value + (";" if k < len(values) - 1 else "")
        if len(line) + len(item) > 70:
            lines.append(line.rstrip())
            line = ""
        line += item
    return [*lines, line]


def read_budget(listing: str | Path):
    """The energy through the surface and the bed of a run, from its listing: a table with ``time_s`` and :data:`BUDGET_TERMS` in J, cumulated."""
    import pandas as pd

    rows = []
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if f"{MARKER} BUDGET" in line:
                rows.append([float(v) for v in line.split(f"{MARKER} BUDGET")[1].split()])
    return pd.DataFrame(rows, columns=["time_s", *BUDGET_TERMS])
