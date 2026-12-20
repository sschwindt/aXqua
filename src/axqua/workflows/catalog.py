"""The workflows, as data.

The page of a workflow in the documentation has one section per phase and one subsection per step, with the titles and in the order used here (``tests/test_workflows.py``). Change both together.
"""

from __future__ import annotations

from dataclasses import replace

from axqua.workflows.model import Action, Phase, Step, Workflow, WorkflowError

GEODATA = Step(
    "geodata", "Draw the geodata layers",
    "The model needs a terrain model (GeoTIFF), the outline of the model area, and the lines where water enters and leaves. Mesh zones, a channel centerline and roughness zones improve the model. "
    "Draw the layers in QGIS as GeoPackages in the reference system of the project, and select them in the case settings on the pages *Geodata* and *Liquid boundaries*.",
    Action("settings", "geodata", "Open the case settings"), done="geodata")

ROUGHNESS = Step(
    "roughness", "Estimate the bed roughness",
    "Enter a representative grain size of the bed in millimeters. The window *Bed roughness* computes a roughness from it, adds an allowance for ripples, dunes or steps where they occur, and enters the same value for all roughness zones. It does not have to be exact: this model only prepares the survey, and the calibration adjusts the roughness of every zone later.",
    Action("window", "roughness-estimate", "Estimate the roughness..."), done="roughness", before_data=True)

BASEFLOW = Step(
    "baseflow", "Set the baseflow discharge",
    "Enter the discharge that you expect on the day of the survey, usually a baseflow at which the river can be waded. The gauging station nearest to the reach is the best source. "
    "The outflow line needs a water level or a stage-discharge relation at this discharge.",
    Action("settings", "boundaries", "Open the liquid boundaries"), done="discharge", before_data=True)

BUILD = Step(
    "build", "Build the model",
    "The preprocessing checks the layers, generates the mesh and writes the input files of TELEMAC. Read the checkup table first: it names what is missing.",
    Action("tab", "preprocessing", "Go to Preprocessing"), done="built", jobs=("preprocessing",), needs=("geodata", "baseflow"), before_data=True)

BASIC_RUN = Step(
    "basic-run", "Run a basic steady simulation",
    "Run the box *Steady 2D* from the dry bed until inflow and outflow agree. The result shows where the water is deep, shallow, fast and slow, which is all the survey planner needs. Do not interpret it beyond that: nothing in this model is calibrated.",
    Action("tab", "hydraulics-telemac", "Go to the simulations"), done="steady", jobs=("steady",), needs=("build",), before_data=True)

SURVEY_PLAN = Step(
    "survey-plan", "Plan the survey",
    "The survey planner places measurements where they inform the calibration, and plans the working day: wading with a velocity probe, drone video, or drifting kayaks. Select *Water temperature* and *Riverbed sediment* as well if the model is to simulate them. If the river cannot be crossed on foot, set an access point on each bank. The planner writes a map and a one-page factsheet for the field.",
    Action("window", "survey-planner", "Open the survey planner"), done="survey-plan", needs=("basic-run",), before_data=True)

SURVEY = Step(
    "survey", "Run the survey",
    "Measure in the field as the factsheet says, and record the position of every point with a DGPS receiver. Note the discharge of the gauging station at the time of the survey. Mark this step as done when the data are on your computer.",
    needs=("survey-plan",), before_data=True)

MEASUREMENTS = Step(
    "measurements", "Enter the measurements",
    "Select the files with the measured values and their positions in the case settings, page *Calibration and validation*, frame *Measurements*. Velocities from a drone or a kayak are measured at the water surface: convert them first with *Surface velocity...* on the tab *Calibration*. Keep measurements from a second discharge apart: they are for the validation, not for the calibration.",
    Action("settings", "ground_truth", "Open the measurements"), done="measurements", needs=("survey",))

SURVEY_DISCHARGE = Step(
    "survey-discharge", "Set the discharge of the survey",
    "Enter the discharge of the survey day, and the water level at the outflow line that belongs to it. The model is compared with the measurements, so it has to compute the flow in which they were taken. Mark this step as done when both values are those of the survey.",
    Action("settings", "boundaries", "Open the liquid boundaries"), needs=("measurements",))

MODEL = Step(
    "model", "Build the model for the surveyed flow",
    "Build the model again, so that its input files have the discharge of the survey and the measurements become calibration points. Check the checkup table for points outside of the model and for elevations that disagree with the terrain model.",
    Action("tab", "preprocessing", "Go to Preprocessing"), done="built-after-data", jobs=("preprocessing",), needs=("geodata", "survey-discharge"))

STEADY = Step(
    "steady", "Simulate the surveyed flow",
    "Run the box *Steady 2D* until inflow and outflow agree. This run is the starting point of the mesh study, of the calibration, and of every unsteady simulation.",
    Action("tab", "hydraulics-telemac", "Go to the simulations"), done="steady-after-data", jobs=("steady",), needs=("model",))

STEADY_3D = Step(
    "steady-3d", "Add a 3D simulation",
    "TELEMAC-3D starts from the steady 2D result. It is worth its computing time where the velocity changes over the depth in a way a depth average hides, for example in bends, at confluences or in deep pools. In a shallow reach it adds little.",
    Action("tab", "hydraulics-telemac", "Go to the simulations"), done="steady-3d", jobs=("build-3d", "steady-3d"), needs=("steady",), optional=True)

MESH_STUDY = Step(
    "mesh-convergence", "Study the mesh convergence",
    "The study repeats the steady simulation on a series of finer and coarser meshes and reports how much the result depends on the mesh. Choose the mesh before the calibration, because calibrated parameters belong to the mesh they were calibrated on.",
    Action("tab", "hydraulics-mesh", "Go to the mesh study"), done="mesh-study", jobs=("mesh-convergence",), needs=("steady",))

CALIBRATION = Step(
    "calibration", "Calibrate the model",
    "The Bayesian calibration adjusts the roughness of the zones and other parameters to the measurements, and reports how certain the calibrated values are. Click *Calibration parameters...* first: the window shows what the calibration varies and within which range.",
    Action("tab", "calibration", "Go to the calibration"), done="calibration", jobs=("calibration", "calibration-multiflow"), needs=("measurements", "mesh-convergence"))

VALIDATION = Step(
    "validation", "Validate the model",
    "Compare the calibrated model with measurements from another flow situation. Without a second survey, the model is calibrated but not validated: say so when you report its results.",
    Action("tab", "calibration", "Go to the validation"), done="validation", jobs=("validation",), needs=("calibration",))

PREPARE = Phase(
    "prepare", "From the map to the survey",
    "A first, rough model shows where to measure. Skip to the measurements if you have them already.",
    (GEODATA, ROUGHNESS, BASEFLOW, BUILD, BASIC_RUN, SURVEY_PLAN, SURVEY, MEASUREMENTS))

STEADY_FLOW = Phase(
    "steady-flow", "Steady hydraulics",
    "With measurements, the model becomes defensible: an adequate mesh, calibrated parameters, and a test against independent data.",
    (SURVEY_DISCHARGE, MODEL, STEADY, STEADY_3D, MESH_STUDY, CALIBRATION, VALIDATION))

UNSTEADY = Phase(
    "unsteady", "Unsteady hydraulics and floods",
    "Flood waves and other discharges that change in time. The run starts from the steady result (hotstart).",
    (Step("hydrograph", "Enter the hydrograph",
          "Select a table with the time and the discharge of every inflow line as *Inflow* on the page *Liquid boundaries*, and build the model again. The first discharge of the table should equal the discharge of the steady run. "
          "Use a stage-discharge relation at the outflow, because its water level rises with the flood.",
          Action("settings", "boundaries", "Open the liquid boundaries"), done="hydrograph"),
     Step("unsteady-run", "Run the unsteady simulation",
          "Submit the box *Unsteady 2D*. Banks and floodplains that were dry at baseflow become part of the river in a flood, so check that the outline of the model reaches beyond the flooded area and that the floodplain has roughness zones of its own.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="unsteady", jobs=("unsteady",), needs=("steady", "hydrograph")),
     Step("unsteady-3d", "Run the flood in 3D",
          "The box *Unsteady 3D* repeats the hydrograph with TELEMAC-3D. It starts from the steady 2D result as well.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="unsteady-3d", jobs=("unsteady",), needs=("unsteady-run",), optional=True)),
    goal=True)

TEMPERATURE = Phase(
    "temperature", "Water temperature",
    "The temperature over the day and along the reach. It needs more data than the flow: the weather, the temperature of the inflow, and loggers in the river. The survey *Water temperature* of the survey planner places the loggers.",
    (Step("temperature-data", "Enter weather and temperatures",
          "Tick *Simulate the water temperature in the unsteady run* on the page *Hydraulic simulation*. Select the weather series, the surface model for the shade, and the loggers with their positions. The table of the inflow needs a temperature column for every inflow line.",
          Action("settings", "heat", "Open the water temperature"), done="temperature-data"),
     Step("temperature-run", "Run the temperature simulation",
          "The temperature is part of the box *Unsteady 2D*. The run ends with a comparison with the loggers.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="temperature-run", jobs=("unsteady",), needs=("steady", "temperature-data")),
     Step("temperature-calibration", "Calibrate the temperature",
          "Calibrate the flow first. Then tick *Calibrate the water temperature instead of the flow* in the box of the calibration. Start with the sensitivity, which shows what the loggers can determine.",
          Action("tab", "calibration", "Go to the calibration"), done="temperature-calibration", jobs=("calibration",), needs=("temperature-run",), optional=True)),
    goal=True)

MORPHODYNAMICS = Phase(
    "morphodynamics", "Sediment transport and morphodynamics",
    "Sediment transport and bed elevation change with GAIA, the sediment module of TELEMAC.",
    (Step("sediment-data", "Enter the sediment data",
          "Switch on the sediment transport on the page *Morphodynamic simulation*, and enter the grain sizes and the transport formula. Grain sizes are needed for the whole bed, and a calibration needs observations of two points in time: the survey *Riverbed sediment* of the survey planner covers both.",
          Action("settings", "morphodynamics", "Open the morphodynamics"), done="sediment-data"),
     Step("sediment-run", "Run with sediment transport",
          "Build the model again. GAIA then runs together with the steady and the unsteady simulation. A flood moves more sediment than a baseflow, so the unsteady simulation is usually the one of interest.",
          Action("tab", "hydraulics-morphodynamics", "Go to the morphodynamics"), done="sediment-run", jobs=("steady", "unsteady"), needs=("steady", "sediment-data"))),
    goal=True)

RIVER = Workflow(
    "river", "I", "River simulations",
    "From the terrain model to a calibrated and validated model of a river reach with TELEMAC, and on to floods, water temperature and sediment transport as far as you need.",
    fits="For river reaches without considerable concrete structures and without pressurized flow. A small weir or a bridge is no obstacle, as long as the project asks for the water levels and velocities of the reach and not for the flow at the structure itself.",
    phases=(PREPARE, STEADY_FLOW, UNSTEADY, TEMPERATURE, MORPHODYNAMICS))

# -- II. River simulations with hydraulic structures ------------------------------------
# The same steps up to the survey, which only prepare it and are pointless where nothing can be measured yet. The roughness estimate is not one of them: without measurements, it is the roughness of the model.

STRUCTURE_PREPARE = Phase(
    "prepare", "From the map to the survey",
    "A first, rough model of the reach with TELEMAC shows where to measure. Skip to the measurements if you have them already.",
    (replace(GEODATA, text="The terrain model (GeoTIFF), the outline of the model area, and the lines where water enters and leaves describe the reach for TELEMAC and for OpenFOAM. Draw the layers in QGIS, and select them in the case settings on the pages *Geodata* and *Liquid boundaries*. "
             "A channel or a structure that was drawn in Blender needs no layers: read the model with the button *Blender* on the page *OpenFOAM*, frame *Geometry from CAD or Blender*."),
     Step("structures", "Draw the structures",
          "Draw dams, weirs, walls, piers, abutments and bridge decks with their elevations: the button *Draw* beside the setting *Structures* on the page *Geodata* prepares the layer. TELEMAC and OpenFOAM read the same layer. The structures of a Blender model are part of it, so they do not have to be drawn.",
          Action("settings", "geodata", "Open the geodata"), done="structures"),
     replace(ROUGHNESS, text="Enter a representative grain size of the bed in millimeters. The window *Bed roughness* computes a roughness from it and enters the same value for all roughness zones. The calibration adjusts it later. Where nothing can be measured, the estimate remains the roughness of the model, so simulate its lowest and highest plausible value as well."),
     *(replace(step, needs_data=True) for step in (BASEFLOW, BUILD, BASIC_RUN, SURVEY_PLAN, SURVEY, MEASUREMENTS))))

REACH_FLOW = Phase(
    "reach-flow", "The flow of the reach with TELEMAC",
    "TELEMAC computes the water surface and the flow of the whole reach, from which the OpenFOAM model starts.",
    (replace(SURVEY_DISCHARGE, title="Set the discharge to simulate",
             text="Enter the discharge of the survey day and the water level at the outflow line that belongs to it. For a structure that is only planned, enter the design discharge. Where several discharges matter, begin with the highest one: the OpenFOAM mesh reaches as high as the water surface of TELEMAC. Mark this step as done when both values are right."),
     replace(MODEL, title="Build the TELEMAC model",
             text="Build the model, again if it prepared a survey, so that its input files have the discharge to simulate. Read the checkup table, and give every opening between piers and walls at least five cells across the flow."),
     replace(STEADY, title="Simulate the reach",
             text="Run the box *Steady 2D* until inflow and outflow agree. The OpenFOAM model takes its mesh height, its first water surface and its first velocities from this result. Look at the report on the bridges in the log: it says whether the water reaches a deck."),
     replace(STEADY_3D, text="TELEMAC-3D is worth its computing time where the approach flow changes over the depth, for example in a bend above the structure. At the structure itself, OpenFOAM resolves the flow over the depth anyway.")))

STRUCTURE_FLOW = Phase(
    "structure-flow", "The flow at the structure with OpenFOAM",
    "OpenFOAM resolves the structure in three dimensions: water under pressure below a deck, a jet below a weir, the pools of a fishway.",
    (Step("openfoam-settings", "Choose the OpenFOAM model",
          "Tick *Simulate with OpenFOAM* at the top of the page *OpenFOAM*; its settings are locked until then. Select *vof* as *Free surface* where the shape of the water surface is a result, and *rigid-lid* for quick first runs without a step in the water surface. Select a cell size that divides every opening into at least eight cells (page *Mesh configuration*, frame *OpenFOAM lattice*). "
          "A long reach does not have to be computed as a whole: *Outline of the OpenFOAM model* limits it to the surroundings of the structure, and the button *Around structures* draws this outline. The model then gets its discharge and its water level from the TELEMAC result where the water crosses the outline.",
          Action("settings", "openfoam", "Open the OpenFOAM settings"), done="openfoam-settings"),
     Step("openfoam-run", "Build and run the OpenFOAM model",
          "Click *Build* in the box *Free surface (VOF)*. The build takes the water surface of the TELEMAC result, writes the mesh and states the number of time steps. Then click *Submit*. The run is long enough when inflow and outflow agree and the water levels near the structure no longer change.",
          Action("tab", "hydraulics-openfoam", "Go to OpenFOAM"), done="openfoam-run", jobs=("openfoam-build", "openfoam-run"), needs=("steady", "openfoam-settings")),
     Step("openfoam-mesh", "Study the mesh convergence",
          "Select *OpenFOAM* on the sub-tab *Mesh convergence*. The study repeats the run with coarser and finer cells and reports how much the result depends on them. The mesh of TELEMAC needs no study of its own here, because its result is only the start of the OpenFOAM run.",
          Action("tab", "hydraulics-mesh", "Go to the mesh study"), done="openfoam-mesh-study", jobs=("openfoam-mesh-convergence",), needs=("openfoam-run",)),
     Step("openfoam-calibration", "Calibrate the model",
          "Submit the box *Calibration of the OpenFOAM model (BAL)*. It adjusts the bed roughness to the measured velocities. Each of its many runs uses a coarse mesh below a fixed water surface, which TELEMAC computes first.",
          Action("tab", "calibration", "Go to the calibration"), done="openfoam-calibration", jobs=("openfoam-calibration",), needs=("measurements", "openfoam-mesh"), needs_data=True),
     Step("openfoam-validation", "Validate the model",
          "Compare the calibrated model with measurements from another flow situation. Without a second survey, the model is calibrated but not validated: say so when you report its results.",
          Action("tab", "calibration", "Go to the validation"), done="openfoam-validation", jobs=("openfoam-validation",), needs=("openfoam-calibration",), needs_data=True)))

STRUCTURE_UNSTEADY = Phase(
    "unsteady", "Unsteady hydraulics and floods",
    "A flood wave at the structure: TELEMAC computes the whole flood, and OpenFOAM the part of it that matters.",
    (UNSTEADY.steps[0],
     replace(UNSTEADY.steps[1], title="Run the flood with TELEMAC",
             text="Submit the box *Unsteady 2D*. OpenFOAM takes three things from its result: the state from which its run starts, the area that gets wet, and the highest water level at each place."),
     Step("openfoam-hydrograph", "Run the flood with OpenFOAM",
          "Tick *Simulate a hydrograph with OpenFOAM* on the page *OpenFOAM* and choose the part around the peak: OpenFOAM computes every second with many time steps, so minutes are affordable and hours usually are not. Then click *Build* and *Submit* in the box *Unsteady (hydrograph)*.",
          Action("tab", "hydraulics-openfoam", "Go to OpenFOAM"), done="openfoam-hydrograph", jobs=("openfoam-unsteady-build", "openfoam-unsteady"), needs=("unsteady-run", "openfoam-run"))),
    goal=True)

STRUCTURE_TEMPERATURE = Phase(
    "temperature", "Water temperature",
    "Layers of warm and cold water, for example in the pool above a weir. They need the weather and the temperature of the inflow over time.",
    (Step("temperature-data", "Enter weather and temperatures",
          "Select the weather series on the page *Hydraulic simulation*, frame *Water temperature*, and enter how fast the light fades in the water. The table of the inflow needs dates and a temperature column for every inflow line. Then tick *Simulate the water temperature with OpenFOAM* on the page *OpenFOAM*.",
          Action("settings", "heat", "Open the water temperature"), done="openfoam-temperature-data"),
     Step("openfoam-temperature", "Run the temperature simulation",
          "Click *Build* and *Submit* in the box *Water temperature in three dimensions*. It computes the layers below the water surface of the steady 2D result, so the discharge should hardly change during the period.",
          Action("tab", "hydraulics-openfoam", "Go to OpenFOAM"), done="openfoam-temperature", jobs=("openfoam-temperature-build", "openfoam-temperature"), needs=("steady", "temperature-data"))),
    goal=True)

STRUCTURE_SEDIMENT = Phase(
    "morphodynamics", "Fine sediment",
    "Where fine sediment settles at the structure, with the solver of Nils Reidar Olsen. The bed elevation does not change in this simulation.",
    (Step("sediment-data", "Enter the fine sediment",
          "Tick *Simulate the fine sediment* on the page *Morphodynamic simulation*, and enter the grain size and the concentration at the inflow. If the question is how the gravel bed itself erodes or rises, use the morphodynamics of TELEMAC in workflow I.",
          Action("settings", "fine_sediment", "Open the fine sediment"), done="fine-sediment-data"),
     Step("sediment-run", "Run with fine sediment",
          "Select *OpenFOAM* on the sub-tab *Morphodynamics*, then click *Build* and *Submit* in the box *Fine sediment over a fixed bed*. The result shows how much sediment each part of the bed takes up.",
          Action("tab", "hydraulics-morphodynamics", "Go to the morphodynamics"), done="fine-sediment-run", jobs=("openfoam-sediment-build", "openfoam-sediment"), needs=("steady", "sediment-data"))),
    goal=True)

STRUCTURES = Workflow(
    "structures", "II", "River simulations with hydraulic structures",
    "Rivers and channels with prominent concrete structures or pressurized flow, from TELEMAC to OpenFOAM.",
    fits="For weirs, fishways, culverts and bridges whose own flow is the question of the project, with pressurized flow or with strong flow over the depth. TELEMAC computes the reach, and OpenFOAM the structure. If only the water levels and velocities of the reach matter, the bridges, culverts and weirs of workflow I are sufficient and much faster.",
    phases=(STRUCTURE_PREPARE, REACH_FLOW, STRUCTURE_FLOW, STRUCTURE_UNSTEADY, STRUCTURE_TEMPERATURE, STRUCTURE_SEDIMENT), plannable=True)

#: The workflows in the order of the menu. One without phases is announced only.
WORKFLOWS: tuple[Workflow, ...] = (
    RIVER,
    STRUCTURES,
    Workflow("reservoir", "III", "Reservoir and lake simulations",
             "Reservoirs, lakes and estuaries."),
    Workflow("catchment", "IV", "Agro-hydrologic and catchment simulations",
             "Rain, infiltration and runoff on fields and in catchments."),
    Workflow("ecohydraulics", "V", "Ecohydraulics",
             "Habitat, fish passability, stranding risk and habitat restoration, based on the results of the other workflows."),
)


def get(key: str) -> Workflow:
    """The workflow *key*; also found by its numeral."""
    for workflow in WORKFLOWS:
        if str(key).strip().lower() in (workflow.key, workflow.numeral.lower()):
            return workflow
    raise WorkflowError(f"there is no workflow {key!r}", subject="workflow", remedy="The workflows: " + ", ".join(w.key for w in WORKFLOWS))
