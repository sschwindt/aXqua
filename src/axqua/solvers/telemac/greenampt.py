"""Generate ``runoff_greenampt.f``: Green-Ampt infiltration, rain and evaporation.

TELEMAC-2D v9.1.1 calls ``RUNOFF_GREENAMPT`` from ``prosou.f`` when ``RAINFALL-RUNOFF MODEL : 3`` and ``RAIN OR EVAPORATION : YES``. A routine of that name in the ``FORTRAN FILE`` folder replaces the shipped one, which is how this module brings in what TELEMAC lacks (see :mod:`axqua.hydrology.greenampt` for the physics and the papers):

* the infiltration kernel of de Vos et al. (2024): Sadeghi's explicit solution with Chu's ponding for unsteady rain, ponded water infiltrating after the rain, and ponding by run-on as aXqua's extension; or the exact capacity on the infiltrated depth, or TELEMAC's own equations for comparison;
* ``Ks`` and ``a = psi (theta_s - theta_i)`` per node, read by the routine from the geometry with TELEMAC's ``FIND_VARIABLE`` (only ``Ks`` is spatial in the shipped routine), and per soil zone two values a calibration can change (:func:`calibration_names`);
* a hyetograph and an evaporation series from ``FORMATTED DATA FILE 1`` (``forcing.txt``), where the shipped routine knows one constant rate;
* evaporation of the surface water left after infiltration (the shipped routine stops on negative rain).

The routine computes each step from the state at the start of the step and commits it when the next step begins, because ``PROSOU`` runs once per sub-iteration of a step (``NUMBER OF SUB-ITERATIONS FOR NON-LINEARITIES``): updating the state on every call would count the infiltration of a step several times. At every listing printout it writes the volumes of rain, infiltration and evaporation so far as one line ``AXQUA HYDROLOGY t rain infiltrated evaporated`` [s, m3], which the report of the run reads (:mod:`axqua.hydrology.report`).

TELEMAC-2D names and prints four private arrays only (``NAMES OF PRIVATE VARIABLES``, letters N, O, R and Z), so the soil is not read through them: all four are results. The infiltrated depth, and at the nodes of every liquid line the discharge through it, the volume so far and the largest discharge so far, from TELEMAC's own ``FLUX_BOUNDARIES`` (the ``FLUX BOUNDARY`` of the listing, summed over the processors, positive where water leaves). Every subdomain knows the liquid line of its boundary nodes, so a result merged from a parallel run holds the same value at every node of a line. They are one time step behind: ``PROSOU`` runs before ``BILAN`` computes the fluxes of the step. With suspended sediment (GAIA's classes are TELEMAC's tracers, in g/l), the last array is the sediment that has left through the line, in kg: the discharge of every boundary node (``FLBOR``) times the concentration at the node at the start of the step, as ``flux_trac.f`` computes the flux of the finite-volume kernel, over all suspended classes. The bed load through a line is not part of it.

The per-node update is line for line the one of :func:`axqua.hydrology.greenampt.step`; the tests compare a TELEMAC run on a closed flat basin with that reference.
"""

from __future__ import annotations

import logging
from pathlib import Path

from axqua.config import Config
from axqua.hydrology.greenampt import KERNELS, SADEGHI_C0, SADEGHI_C1, SADEGHI_C2
from axqua.solvers.telemac.fortran import FIXED_FORM_LIMIT, _dbl

log = logging.getLogger("axqua")

#: The soil of a node in the geometry, which the routine reads with ``FIND_VARIABLE`` as TELEMAC reads its private variables (16 characters of the name): name and unit. ``SOIL ZONE`` is the zone of the soil table, on which the calibration values of a zone act.
SOIL_VARIABLES = (
    ("KS", "MM/H"),
    ("GA SUCTION A", "M"),
    ("GA DELTA THETA", ""),
    ("SOIL ZONE", ""),
)

#: The private variables, in the order of TELEMAC's private arrays: name and unit, 16 characters each, all written by the routine. The last three hold values at the nodes of the liquid lines and zero elsewhere. With suspended sediment, :data:`SEDIMENT_VARIABLE` takes the place of the last (:func:`private_variables`).
PRIVATE_VARIABLES = (
    ("INFILTRATED", "M"),
    ("OUTFLOW", "M3/S"),
    ("OUTFLOW VOLUME", "M3"),
    ("PEAK OUTFLOW", "M3/S"),
)

#: The suspended sediment that has left through a liquid line so far, in place of the peak discharge, because TELEMAC-2D has only four private arrays.
SEDIMENT_VARIABLE = ("SEDIMENT YIELD", "KG")

#: The results of the liquid lines, as HydroBayesCal is told their names (:func:`axqua.calibration.emit_hbc_config`).
LINE_RESULTS = (*(name for name, _ in PRIVATE_VARIABLES[1:]), SEDIMENT_VARIABLE[0])

#: Prefixes of the calibration values per soil zone in the routine: the decimal logarithm of a factor on Ks (0 keeps Ks; Ks is log-normally distributed in a soil, so a calibration varies its logarithm) and the initial water content. HydroBayesCal rewrites the line ``HMP_LKS<zone> = ...`` for the parameter ``f.HMP_LKS<zone>``.
KS_FACTOR = "HMP_LKS"
INITIAL_WATER = "HMP_THI"

#: Graphic printout letters of the four private arrays in TELEMAC-2D.
PRIVATE_LETTERS = ("N", "O", "R", "Z")

#: The marker of the volume line in the listing.
BUDGET_MARKER = "AXQUA HYDROLOGY"


def private_variables(cfg: Config) -> tuple[tuple[str, str], ...]:
    """The four private variables of the case, names and units."""
    if cfg.morphodynamics.suspended_classes:
        return (*PRIVATE_VARIABLES[:-1], SEDIMENT_VARIABLE)
    return PRIVATE_VARIABLES


def private_names(cfg: Config) -> list[str]:
    """Their names in the 32 characters of ``NAMES OF PRIVATE VARIABLES``."""
    return [f"{name:<16}{unit:<16}" for name, unit in private_variables(cfg)]


def calibration_names(zones) -> list[str]:
    """The ``f.`` parameters of the routine for the soil zones *zones* (a dict id -> :class:`axqua.hydrology.soil.ZoneSoil`): per zone the logarithm of a factor on Ks and the initial water content."""
    out = []
    for zone_id in sorted(zones):
        out += [f"f.{KS_FACTOR}{zone_id}", f"f.{INITIAL_WATER}{zone_id}"]
    return out


def _zones(cfg: Config) -> dict:
    """The soil zones of the case, or none where nothing infiltrates."""
    from axqua.hydrology import soil

    if cfg.hydrology.infiltration == "none":
        return {}
    return soil.case_zones(cfg)


def write_runoff_routine(cfg: Config) -> Path:
    """Write ``<model>/<user_fortran>/runoff_greenampt.f`` for the case; returns the folder (the ``FORTRAN FILE``)."""
    h = cfg.hydrology
    kernel = h.green_ampt if h.infiltration == "green-ampt" else "exact"
    if kernel not in KERNELS:
        raise ValueError(f"unknown Green-Ampt solution {kernel!r}")
    kernel_id = KERNELS.index(kernel) + 1
    body: list[str] = []

    def stmt(text: str) -> None:
        line = "      " + text
        if len(line) > FIXED_FORM_LIMIT:
            raise ValueError(f"generated Fortran line exceeds 72 columns: {line!r}")
        body.append(line)

    def cont(text: str) -> None:
        line = "     &  " + text
        if len(line) > FIXED_FORM_LIMIT:
            raise ValueError(f"generated Fortran line exceeds 72 columns: {line!r}")
        body.append(line)

    def comment(text: str = "") -> None:
        line = f"!     {text}" if text else "!"
        if len(line) > FIXED_FORM_LIMIT:
            raise ValueError(f"generated Fortran comment exceeds 72 columns: {line!r}")
        body.append(line)

    sediment = cfg.morphodynamics.suspended_classes > 0
    comment("axqua-generated RUNOFF_GREENAMPT (replaces TELEMAC's routine)")
    comment(f"  infiltration: {kernel}"
            + (" (de Vos et al. 2024, Sadeghi + Chu)" if kernel == "sadeghi" else ""))
    comment(f"  ponding by run-on: {'yes' if h.ponding_by_runon else 'no'}"
            f" (deeper than {h.runon_depth:g} m)")
    comment("  Ks [mm/h], a = psi (theta_s - theta_i) [m] and dtheta per")
    comment("  node from the private variables of the geometry; rain and")
    comment("  evaporation [mm/h] from FORMATTED DATA FILE 1, constant from")
    comment("  each row to the next. The state of a step is committed when")
    comment("  the next step begins: PROSOU runs once per sub-iteration.")
    body.append("      SUBROUTINE RUNOFF_GREENAMPT")
    body.append("     & (PLUIE,ACCINF,ACCROFF,ACCROF_OLD,RAIN_MPS,KS,")
    body.append("     &  RAIN_HDUR,FILES,FO2,NPOIN,MESH,RFM,FCAPA)")
    stmt("USE BIEF")
    stmt("USE DECLARATIONS_TELEMAC2D, ONLY: DT,LT,AT,HN,ENTET,T2DFO1,")
    cont("PRIVE,VOLU2D,T2DGEO,NUMLIQ,NFRLIQ,FLUX_BOUNDARIES"
         + (",TN," if sediment else ""))
    if sediment:
        cont("NTRAC,FLBOR")
    stmt("USE INTERFACE_PARALLEL, ONLY : P_SUM")
    stmt("USE MOD_FIND_VARIABLE")
    stmt("USE DECLARATIONS_SPECIAL")
    stmt("IMPLICIT NONE")
    stmt("INTEGER         , INTENT(IN)    :: NPOIN,FO2")
    stmt("DOUBLE PRECISION, INTENT(IN)    :: RAIN_MPS,RAIN_HDUR")
    stmt("DOUBLE PRECISION, INTENT(INOUT) :: ACCROFF(NPOIN),RFM(NPOIN)")
    stmt("DOUBLE PRECISION, INTENT(INOUT) :: FCAPA(NPOIN)")
    stmt("TYPE(BIEF_OBJ)  , INTENT(INOUT) :: PLUIE,ACCROF_OLD,KS")
    stmt("TYPE(BIEF_OBJ)  , INTENT(INOUT) :: ACCINF")
    stmt("TYPE(BIEF_FILE) , INTENT(IN)    :: FILES(*)")
    stmt("TYPE(BIEF_MESH) , INTENT(INOUT) :: MESH")
    # every local carries the HMP_ prefix, like the generated USER_RAIN: BIEF and
    # DECLARATIONS_SPECIAL bring a large namespace and a clash does not compile
    stmt(f"INTEGER, PARAMETER :: HMP_KRN = {kernel_id}")
    stmt(f"LOGICAL, PARAMETER :: HMP_RUN = "
         f"{'.TRUE.' if h.ponding_by_runon else '.FALSE.'}")
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_HRN = {_dbl(float(h.runon_depth))}")
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_SC0 = {_dbl(SADEGHI_C0)}")
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_SC1 = {_dbl(SADEGHI_C1)}")
    stmt(f"DOUBLE PRECISION, PARAMETER :: HMP_SC2 = {_dbl(SADEGHI_C2)}")
    stmt("DOUBLE PRECISION, PARAMETER :: HMP_BIG = 1.D30")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_TT(:),HMP_RR(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_EE(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_F0(:),HMP_F1(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_E0(:),HMP_E1(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_TP0(:),HMP_TP1(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_FP0(:),HMP_FP1(:)")
    stmt("LOGICAL, ALLOCATABLE, SAVE :: HMP_PD0(:),HMP_PD1(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_KN(:),HMP_AN(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_DN(:),HMP_ZN(:)")
    stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_QV(:),HMP_QP(:)")
    if sediment:
        stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_QS(:),HMP_CB(:)")
        stmt("DOUBLE PRECISION, ALLOCATABLE, SAVE :: HMP_FS(:)")
    stmt("DOUBLE PRECISION, SAVE :: HMP_DTO = 0.D0")
    stmt("DOUBLE PRECISION, PARAMETER :: HMP_EPS = 1.D-20")
    stmt("LOGICAL, SAVE :: HMP_DEJA = .FALSE.")
    stmt("INTEGER, SAVE :: HMP_LT = -1, HMP_LTP = -1, HMP_IX = 1")
    stmt("INTEGER, SAVE :: HMP_NT = 0")
    stmt("DOUBLE PRECISION, SAVE :: HMP_P0 = 0.D0, HMP_P1 = 0.D0")
    stmt("INTEGER HMP_I,HMP_UL,HMP_J,HMP_K,HMP_N,HMP_IE")
    stmt("DOUBLE PRECISION HMP_BID")
    stmt("DOUBLE PRECISION HMP_TM,HMP_RI,HMP_RE,HMP_KS,HMP_A,HMP_DTH")
    stmt("DOUBLE PRECISION HMP_H0,HMP_SUP,HMP_INF,HMP_CAP,HMP_EVA,HMP_F")
    stmt("DOUBLE PRECISION HMP_TGA,HMP_C1,HMP_VR,HMP_VI,HMP_VE,HMP_AR")
    zones = _zones(cfg)
    ids = sorted(zones)
    if ids:
        stmt(f"INTEGER, PARAMETER :: HMP_NZ = {len(ids)}")
        stmt("DOUBLE PRECISION, SAVE :: HMP_ZI(HMP_NZ),HMP_PS(HMP_NZ)")
        stmt("DOUBLE PRECISION, SAVE :: HMP_TS(HMP_NZ),HMP_TB(HMP_NZ)")
        stmt("DOUBLE PRECISION, SAVE :: HMP_KF(HMP_NZ),HMP_TI(HMP_NZ)")
        for zone_id in ids:
            stmt(f"DOUBLE PRECISION {KS_FACTOR}{zone_id},{INITIAL_WATER}{zone_id}")
    comment()
    comment("first call: read the forcing table, allocate the state")
    stmt("IF(.NOT.HMP_DEJA) THEN")
    stmt("  HMP_UL=FILES(T2DFO1)%LU")
    stmt("  REWIND(HMP_UL)")
    stmt("  READ(HMP_UL,*)")
    stmt("  READ(HMP_UL,*)")
    stmt("  READ(HMP_UL,*) HMP_NT")
    stmt("  IF(HMP_NT.LT.2) THEN")
    stmt("    WRITE(LU,*) 'RUNOFF_GREENAMPT: FORCING NEEDS 2 ROWS AT LEAST'")
    stmt("    CALL PLANTE(1)")
    stmt("    STOP")
    stmt("  ENDIF")
    stmt("  ALLOCATE(HMP_TT(HMP_NT),HMP_RR(HMP_NT),HMP_EE(HMP_NT))")
    stmt("  DO HMP_I=1,HMP_NT")
    stmt("    READ(HMP_UL,*) HMP_TT(HMP_I),HMP_RR(HMP_I),HMP_EE(HMP_I)")
    stmt("  ENDDO")
    stmt("  ALLOCATE(HMP_F0(NPOIN),HMP_F1(NPOIN),HMP_E0(NPOIN))")
    stmt("  ALLOCATE(HMP_E1(NPOIN),HMP_TP0(NPOIN),HMP_TP1(NPOIN))")
    stmt("  ALLOCATE(HMP_FP0(NPOIN),HMP_FP1(NPOIN))")
    stmt("  ALLOCATE(HMP_PD0(NPOIN),HMP_PD1(NPOIN))")
    stmt("  HMP_F0=0.D0")
    stmt("  HMP_F1=0.D0")
    stmt("  HMP_E0=0.D0")
    stmt("  HMP_E1=0.D0")
    stmt("  HMP_TP0=0.D0")
    stmt("  HMP_TP1=0.D0")
    stmt("  HMP_FP0=0.D0")
    stmt("  HMP_FP1=0.D0")
    stmt("  HMP_PD0=.FALSE.")
    stmt("  HMP_PD1=.FALSE.")
    stmt("  ALLOCATE(HMP_KN(NPOIN),HMP_AN(NPOIN),HMP_DN(NPOIN))")
    stmt("  ALLOCATE(HMP_ZN(NPOIN))")
    stmt("  ALLOCATE(HMP_QV(MAX(NFRLIQ,1)),HMP_QP(MAX(NFRLIQ,1)))")
    if sediment:
        stmt("  ALLOCATE(HMP_QS(MAX(NFRLIQ,1)),HMP_FS(MAX(NFRLIQ,1)))")
        stmt("  ALLOCATE(HMP_CB(MAX(MESH%NPTFR,1)))")
        stmt("  HMP_QS=0.D0")
        stmt("  HMP_CB=0.D0")
    stmt("  HMP_QV=0.D0")
    stmt("  HMP_QP=0.D0")
    stmt("  HMP_ZN=0.D0")
    comment("  the soil of each node, from the geometry")
    for (name, _), array in zip(SOIL_VARIABLES, ("HMP_KN", "HMP_AN", "HMP_DN", "HMP_ZN")):
        stmt("  CALL FIND_VARIABLE(FILES(T2DGEO)%FMT,FILES(T2DGEO)%LU,")
        cont(f"'{name:<16}',{array},NPOIN,HMP_IE,")
        cont("RECORD=0,TIME_RECORD=HMP_BID)")
        if name != "SOIL ZONE" or ids:
            stmt("  IF(HMP_IE.NE.0) THEN")
            stmt("    WRITE(LU,*) 'RUNOFF_GREENAMPT: NOT IN THE GEOMETRY:',")
            cont(f"' {name}'")
            stmt("    CALL PLANTE(1)")
            stmt("    STOP")
            stmt("  ENDIF")
    if ids:
        comment("  calibratable: HydroBayesCal rewrites the lines of the")
        comment(f"  parameters f.{KS_FACTOR}<zone> (log10 of a factor on Ks) and")
        comment(f"  f.{INITIAL_WATER}<zone> (the initial water content)")
        for zone_id in ids:
            stmt(f"  {KS_FACTOR}{zone_id} = 0.D0")
            stmt(f"  {INITIAL_WATER}{zone_id} = {_dbl(float(zones[zone_id].theta_i))}")
        for j, zone_id in enumerate(ids, start=1):
            z = zones[zone_id]
            stmt(f"  HMP_ZI({j})={_dbl(float(zone_id))}")
            stmt(f"  HMP_PS({j})={_dbl(float(z.suction_m))}")
            stmt(f"  HMP_TS({j})={_dbl(float(z.theta_s))}")
            stmt(f"  HMP_TB({j})={_dbl(float(z.theta_i))}")
            stmt(f"  HMP_KF({j})=10.D0**{KS_FACTOR}{zone_id}")
            stmt(f"  HMP_TI({j})={INITIAL_WATER}{zone_id}")
        comment("  the values of each zone; the soil of the geometry where the")
        comment("  initial water content is the one the case was built with")
        stmt("  DO HMP_I=1,NPOIN")
        stmt("    HMP_N=NINT(HMP_ZN(HMP_I))")
        stmt("    DO HMP_J=1,HMP_NZ")
        stmt("      IF(NINT(HMP_ZI(HMP_J)).EQ.HMP_N) THEN")
        stmt("        HMP_KN(HMP_I)=HMP_KN(HMP_I)*HMP_KF(HMP_J)")
        stmt("        IF(HMP_TI(HMP_J).NE.HMP_TB(HMP_J)) THEN")
        stmt("          HMP_DN(HMP_I)=MAX(HMP_TS(HMP_J)-HMP_TI(HMP_J),0.D0)")
        stmt("          HMP_AN(HMP_I)=HMP_PS(HMP_J)*HMP_DN(HMP_I)")
        stmt("        ENDIF")
        stmt("      ENDIF")
        stmt("    ENDDO")
        stmt("  ENDDO")
        stmt("  DO HMP_J=1,HMP_NZ")
        stmt("    WRITE(LU,'(A,I8,A,ES14.6,A,ES14.6)')")
        cont("' RUNOFF_GREENAMPT (AXQUA): SOIL ZONE',NINT(HMP_ZI(HMP_J)),")
        cont("' KS FACTOR',HMP_KF(HMP_J),' THETA_I',HMP_TI(HMP_J)")
        stmt("  ENDDO")
    stmt("  DO HMP_I=1,NPOIN")
    stmt("    KS%R(HMP_I)=HMP_KN(HMP_I)")
    stmt("  ENDDO")
    stmt("  HMP_DEJA=.TRUE.")
    stmt("  WRITE(LU,*) 'RUNOFF_GREENAMPT (AXQUA): ',HMP_NT,")
    cont(f"' FORCING ROWS, KERNEL {kernel.upper()}'")
    stmt("ENDIF")
    comment()
    comment("commit the step before, once per step, with the discharge")
    comment("through each liquid line in that step (BILAN, positive out).")
    comment("A line without flow gets HMP_EPS: HydroBayesCal takes a run")
    comment("whose outputs are all zero for one that has not run")
    stmt("IF(LT.NE.HMP_LT) THEN")
    stmt("  IF(HMP_LT.GE.0) THEN")
    stmt("    HMP_F0=HMP_F1")
    stmt("    HMP_E0=HMP_E1")
    stmt("    HMP_TP0=HMP_TP1")
    stmt("    HMP_FP0=HMP_FP1")
    stmt("    HMP_PD0=HMP_PD1")
    stmt("    HMP_P0=HMP_P1")
    stmt("    DO HMP_J=1,NFRLIQ")
    stmt("      HMP_QV(HMP_J)=HMP_QV(HMP_J)+FLUX_BOUNDARIES(HMP_J)*HMP_DTO")
    stmt("      HMP_QP(HMP_J)=MAX(HMP_QP(HMP_J),FLUX_BOUNDARIES(HMP_J))")
    stmt("    ENDDO")
    if sediment:
        comment("    suspended sediment through each line [kg], g/l times m3")
        stmt("    HMP_FS=0.D0")
        stmt("    DO HMP_K=1,MESH%NPTFR")
        stmt("      HMP_J=NUMLIQ%I(HMP_K)")
        stmt("      IF(HMP_J.GT.0) THEN")
        stmt("        HMP_FS(HMP_J)=HMP_FS(HMP_J)+FLBOR%R(HMP_K)*HMP_CB(HMP_K)")
        stmt("      ENDIF")
        stmt("    ENDDO")
        stmt("    DO HMP_J=1,NFRLIQ")
        stmt("      IF(NCSIZE.GT.1) HMP_FS(HMP_J)=P_SUM(HMP_FS(HMP_J))")
        stmt("      HMP_QS(HMP_J)=HMP_QS(HMP_J)+HMP_FS(HMP_J)*HMP_DTO")
        stmt("    ENDDO")
    stmt("    DO HMP_K=1,MESH%NPTFR")
    stmt("      HMP_J=NUMLIQ%I(HMP_K)")
    stmt("      IF(HMP_J.GT.0) THEN")
    stmt("        HMP_N=MESH%NBOR%I(HMP_K)")
    stmt("        PRIVE%ADR(2)%P%R(HMP_N)=FLUX_BOUNDARIES(HMP_J)+HMP_EPS")
    stmt("        PRIVE%ADR(3)%P%R(HMP_N)=HMP_QV(HMP_J)+HMP_EPS")
    stmt(f"        PRIVE%ADR(4)%P%R(HMP_N)={'HMP_QS' if sediment else 'HMP_QP'}(HMP_J)+HMP_EPS")
    stmt("      ENDIF")
    stmt("    ENDDO")
    stmt("  ENDIF")
    if sediment:
        comment("  the concentration at the start of the step that begins")
        stmt("  HMP_CB=0.D0")
        stmt("  DO HMP_I=1,NTRAC")
        stmt("    DO HMP_K=1,MESH%NPTFR")
        stmt("      HMP_CB(HMP_K)=HMP_CB(HMP_K)")
        cont("    +TN%ADR(HMP_I)%P%R(MESH%NBOR%I(HMP_K))")
        stmt("    ENDDO")
        stmt("  ENDDO")
    stmt("  HMP_LT=LT")
    stmt("ENDIF")
    comment()
    comment("rain and evaporation [m/s] in force at the middle of [AT-DT, AT]")
    stmt("HMP_TM=AT-0.5D0*DT")
    stmt("HMP_RI=0.D0")
    stmt("HMP_RE=0.D0")
    stmt("IF(HMP_TM.GE.HMP_TT(1)) THEN")
    stmt("  DO")
    stmt("    IF(HMP_IX.GE.HMP_NT) EXIT")
    stmt("    IF(HMP_TM.LT.HMP_TT(HMP_IX+1)) EXIT")
    stmt("    HMP_IX=HMP_IX+1")
    stmt("  ENDDO")
    stmt("  IF(HMP_IX.LT.HMP_NT) THEN")
    stmt("    HMP_RI=MAX(HMP_RR(HMP_IX),0.D0)/3.6D6")
    stmt("    HMP_RE=MAX(HMP_EE(HMP_IX),0.D0)/3.6D6")
    stmt("  ENDIF")
    stmt("ENDIF")
    stmt("HMP_P1=HMP_P0+HMP_RI*DT")
    comment()
    comment("per node: infiltration, evaporation, net surface source")
    stmt("DO HMP_I=1,NPOIN")
    stmt("  HMP_KS=HMP_KN(HMP_I)/3.6D6")
    stmt("  HMP_A=MAX(HMP_AN(HMP_I),0.D0)")
    stmt("  HMP_DTH=MAX(HMP_DN(HMP_I),0.D0)")
    stmt("  HMP_F=HMP_F0(HMP_I)")
    stmt("  HMP_H0=MAX(HN%R(HMP_I),0.D0)")
    stmt("  HMP_SUP=HMP_RI*DT+HMP_H0")
    stmt("  HMP_INF=0.D0")
    stmt("  HMP_CAP=0.D0")
    stmt("  HMP_PD1(HMP_I)=HMP_PD0(HMP_I)")
    stmt("  HMP_TP1(HMP_I)=HMP_TP0(HMP_I)")
    stmt("  HMP_FP1(HMP_I)=HMP_FP0(HMP_I)")
    stmt("  IF(HMP_KS.GT.0.D0) THEN")
    stmt("    IF(HMP_KRN.EQ.3) THEN")
    comment("      TELEMAC's equations: c = P - F, only rain infiltrates")
    stmt("      IF(HMP_F.LE.0.D0) THEN")
    stmt("        HMP_CAP=1.D6")
    stmt("      ELSE")
    stmt("        HMP_CAP=HMP_KS*(1.D0+(HMP_A+(HMP_P0-HMP_F)*HMP_DTH)/HMP_F)")
    stmt("      ENDIF")
    stmt("      HMP_INF=MIN(HMP_RI*DT,HMP_CAP*DT)")
    stmt("    ELSEIF(HMP_KRN.EQ.2.OR.(.NOT.HMP_PD0(HMP_I))) THEN")
    comment("      exact capacity on the infiltrated depth")
    stmt("      IF(HMP_F.LE.0.D0) THEN")
    stmt("        HMP_CAP=HMP_BIG")
    stmt("      ELSE")
    stmt("        HMP_CAP=HMP_KS*(1.D0+HMP_A/HMP_F)")
    stmt("      ENDIF")
    stmt("      HMP_INF=MIN(HMP_SUP,HMP_CAP*DT)")
    stmt("    ELSE")
    comment("      ponded: Sadeghi et al. (2024), time on the ponded curve")
    stmt("      HMP_TGA=HMP_TM-HMP_TP0(HMP_I)")
    stmt("      IF(HMP_A.GT.0.D0.AND.HMP_FP0(HMP_I).GT.0.D0) THEN")
    stmt("        HMP_TGA=HMP_TGA+(HMP_FP0(HMP_I)-HMP_A*")
    cont("LOG(1.D0+HMP_FP0(HMP_I)/HMP_A))/HMP_KS")
    stmt("      ENDIF")
    stmt("      HMP_TGA=MAX(HMP_TGA,0.5D0*DT,1.D-9)")
    stmt("      IF(HMP_A.LE.0.D0) THEN")
    stmt("        HMP_CAP=HMP_KS")
    stmt("      ELSE")
    stmt("        HMP_C1=HMP_SC0+HMP_SC1*SQRT(1.D0+2.D0*HMP_SC2*HMP_A")
    cont("/(HMP_KS*HMP_TGA))")
    stmt("        HMP_CAP=HMP_KS*(1.D0+2.D0*HMP_A/(HMP_KS*HMP_TGA*HMP_C1))")
    stmt("      ENDIF")
    stmt("      HMP_INF=MIN(HMP_SUP,HMP_CAP*DT)")
    stmt("    ENDIF")
    stmt("  ENDIF")
    stmt("  HMP_INF=MAX(HMP_INF,0.D0)")
    stmt("  HMP_EVA=MIN(HMP_RE*DT,MAX(HMP_SUP-HMP_INF,0.D0))")
    stmt("  HMP_F1(HMP_I)=HMP_F+HMP_INF")
    stmt("  HMP_E1(HMP_I)=HMP_E0(HMP_I)+HMP_EVA")
    comment("  ponding (Chu's criterion, or water from upslope), sadeghi only")
    stmt("  IF(HMP_KRN.EQ.1.AND.HMP_KS.GT.0.D0.AND.")
    cont(".NOT.HMP_PD0(HMP_I)) THEN")
    stmt("    IF((HMP_RI.GT.HMP_KS.AND.HMP_F1(HMP_I).GE.")
    cont("HMP_A*HMP_KS/(HMP_RI-HMP_KS)).OR.")
    cont("(HMP_RUN.AND.HMP_H0.GT.HMP_HRN)) THEN")
    stmt("      HMP_PD1(HMP_I)=.TRUE.")
    stmt("      HMP_TP1(HMP_I)=AT")
    stmt("      HMP_FP1(HMP_I)=HMP_F1(HMP_I)")
    stmt("    ENDIF")
    stmt("  ENDIF")
    stmt("  PLUIE%R(HMP_I)=(HMP_RI*DT-HMP_INF-HMP_EVA)/DT")
    stmt("  FCAPA(HMP_I)=MIN(HMP_CAP,HMP_BIG)")
    stmt("  RFM(HMP_I)=HMP_RI*DT")
    stmt("  ACCINF%R(HMP_I)=HMP_F1(HMP_I)")
    stmt("  PRIVE%ADR(1)%P%R(HMP_I)=HMP_F1(HMP_I)")
    stmt("ENDDO")
    comment()
    comment("volumes so far, once per listing printout")
    stmt("IF(ENTET.AND.LT.NE.HMP_LTP) THEN")
    stmt("  HMP_LTP=LT")
    stmt("  HMP_AR=0.D0")
    stmt("  HMP_VI=0.D0")
    stmt("  HMP_VE=0.D0")
    stmt("  DO HMP_I=1,NPOIN")
    stmt("    HMP_AR=HMP_AR+VOLU2D%R(HMP_I)")
    stmt("    HMP_VI=HMP_VI+HMP_F1(HMP_I)*VOLU2D%R(HMP_I)")
    stmt("    HMP_VE=HMP_VE+HMP_E1(HMP_I)*VOLU2D%R(HMP_I)")
    stmt("  ENDDO")
    stmt("  IF(NCSIZE.GT.1) THEN")
    stmt("    HMP_AR=P_SUM(HMP_AR)")
    stmt("    HMP_VI=P_SUM(HMP_VI)")
    stmt("    HMP_VE=P_SUM(HMP_VE)")
    stmt("  ENDIF")
    stmt("  HMP_VR=HMP_P1*HMP_AR")
    stmt(f"  WRITE(LU,'(A,4(1X,ES16.8))') '{BUDGET_MARKER}',AT,")
    cont("HMP_VR,HMP_VI,HMP_VE")
    stmt("ENDIF")
    stmt("HMP_DTO=DT")
    stmt("RETURN")
    stmt("END")

    out_dir = cfg.model_path(cfg.user_fortran_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "runoff_greenampt.f"
    path.write_text("\n".join(body) + "\n")
    log.info("  wrote RUNOFF_GREENAMPT (%s%s) -> %s", kernel,
             ", ponding by run-on" if h.ponding_by_runon and kernel == "sadeghi" else "",
             path)
    return out_dir
