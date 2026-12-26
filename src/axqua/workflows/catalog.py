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

# -- III. Reservoirs and lakes -----------------------------------------------------------
# The fact check of 2026-12-20/21 (RESEARCH.md of the workflow templates): a 2D model is enough for water levels, flood waves, the paths of the through-flow and well-mixed fine sediment; layers of different temperature, inflows that dive below the water of the lake and intakes at a height need TELEMAC-3D. OpenFOAM has computed a whole lake of 31 ha over four days (Abbasi et al. 2016), so for most lakes it computes the surroundings of an intake or a spillway, not the lake.

LAKE_LEVEL = Step(
    "water-level", "Set the level of the lake",
    "Enter the level of the water surface as *Water level at the start* on the page *Initial conditions*. The model then starts with a level lake at this height and does not have to fill it. The operator of the dam or a gauge on the lake gives the level of the survey day. Where an outflow line holds a water level, enter the same level there.",
    Action("settings", "initialization", "Open the initial conditions"), done="water-level")

LAKE_PREPARE = Phase(
    "prepare", "From the map to the survey",
    "A first, rough 2D model of the lake shows where the boat has to go. Skip to the measurements if you have them already.",
    (replace(GEODATA, text="The model needs a terrain model that includes the bed of the lake, the outline of the model area, and the lines where water enters and leaves: one across every inflow and one in front of every outlet, such as a turbine intake, a bottom outlet or a spillway. A terrain model from a flight ends at the water surface, so merge the soundings of an echo sounder into it. "
             "Draw the layers in QGIS as GeoPackages in the reference system of the project, and select them in the case settings on the pages *Geodata* and *Liquid boundaries*. A lake needs no channel centerline; without one, the mesh has triangles of regular shape."),
     replace(ROUGHNESS, text="Enter a representative grain size of the bed in millimeters, for example that of the fine sediment that covers the bed of most reservoirs. The window *Bed roughness* computes a roughness from it and enters the same value for all roughness zones. In deep and slow water the roughness hardly changes the flow: the heat at the surface, the temperature of the inflows and the fine sediment matter more."),
     LAKE_LEVEL,
     replace(BASEFLOW, title="Set the inflows and the outlets",
             text="Enter the discharge of every inflow line. An outlet that takes a given discharge, such as a turbine or a bottom outlet, has the word discharge in the column *Outlet* of the layer of the liquid boundaries and its discharge in *Target flow*; a spillway without an entry takes what the others leave. Use the discharges expected on the day of the survey, which the operator of the dam knows. For a steady run, the outlets have to take as much as the inflows bring.",
             needs_data=True),
     replace(BUILD, needs=("geodata", "water-level", "baseflow"), needs_data=True,
             text="The preprocessing checks the layers, generates the mesh and writes the input files of TELEMAC. Read the checkup table first: it names what is missing and, where every line takes a discharge, how fast the level of the lake would rise or fall."),
     replace(BASIC_RUN, needs_data=True,
             text="Run the box *Steady 2D*. The lake starts level and with the velocities that take the discharge through it, so the run is short. The discharge balance of a lake closes while its large eddies still develop: the log says how much a run of twice the length would still change. The result shows where the water is deep and where it flows, which is all the survey planner needs."),
     replace(SURVEY_PLAN, needs_data=True,
             text="The water of a lake cannot be waded. Select *Boat-based velocimetry (ADCP)* in the survey planner, and *Water temperature* and *Riverbed sediment* if the model is to simulate them: in a lake the planner then places thermistor chains, profiles from the boat, grab samples, sediment traps and turbidity loggers. A drone measures only the velocity at the water surface, which in a lake says little about the flow below it. Set the slipway as the access point. The planner writes a map and a one-page factsheet for the field."),
     replace(SURVEY, needs_data=True,
             text="Go out on a calm day: the wind turns the water of a lake within hours, and waves disturb the ADCP. Agree on the day with the operator of the dam, and keep away from intakes, the spillway and the bottom outlet, which draw water even when the surface looks calm. Record the position of every station, and the level of the lake and the discharges of the inflows and outlets at the time of the survey. Mark this step as done when the data are on your computer."),
     replace(MEASUREMENTS, needs_data=True,
             text="Select the files with the measured values and their positions in the case settings, page *Calibration and validation*, frame *Measurements*. Enter the velocity of every ADCP station at 0.6 of the depth above the bed, as a table or a point layer; reading the files of an ADCP directly is not yet available. The thermistor chains, with the height of every sensor above the bed, belong in the frame *Water temperature* of the page *Hydraulic simulation*; skip this step if the survey measured temperatures only.")))

LAKE_FLOW = Phase(
    "steady-flow", "Steady flow through the lake",
    "The 2D model of the lake, made defensible with the measurements: water levels, the paths of the through-flow, and the time the water stays in the lake.",
    (replace(SURVEY_DISCHARGE, title="Set the flow to simulate", needs=("measurements",),
             text="Enter the level of the lake and the discharges of the inflows and the outlets at the time of the survey. For a reservoir that is only planned, enter its design level and discharges. The model is compared with the measurements, so it has to compute the flow in which they were taken. Mark this step as done when the values are right."),
     MODEL,
     replace(STEADY, title="Simulate the lake",
             text="Run the box *Steady 2D* until inflow and outflow agree and the log no longer reports a change of the eddies. This run is the start of the mesh study, of the calibration, and of every simulation in 3D."),
     replace(MESH_STUDY, text="The study repeats the steady simulation on a series of finer and coarser meshes and reports how much the result depends on the mesh. In a lake, velocities of a few millimeters per second change between any two runs, so judge the study by the points near the inflows and in front of the outlets, where the water flows."),
     replace(CALIBRATION, optional=True, needs_data=True,
             text="The Bayesian calibration adjusts the roughness to the measured velocities and water levels. In a lake it can only determine the roughness where the water flows fast enough, near the inflows and in front of the outlets; elsewhere the ADCP measures what the wind and the layers do, which a steady 2D model does not compute. Skip the step if your stations lie in slow water, and keep the estimate."),
     replace(VALIDATION, optional=True, needs_data=True)))

LAKE_FLOODS = Phase(
    "unsteady", "Floods through the reservoir",
    "How a flood passes the lake: the rise of the level and the discharge over the spillway. The run starts from the steady result (hotstart).",
    (replace(UNSTEADY.steps[0],
             text="Select a table with the time and the discharge of every inflow line as *Inflow* on the page *Liquid boundaries*. A column Q and the name of an outlet, such as Q turbine, gives the operation of that outlet over time; an outlet without one keeps its constant discharge. Then build the model again. The first discharges of the table should equal those of the steady run."),
     replace(UNSTEADY.steps[1],
             text="Submit the box *Unsteady 2D*. A lake stores much of a flood and releases it later, so let the run continue after the peak until the level falls again. Compare the highest level with the crest of the dam and with the level at which the operator opens the gates.")),
    goal=True)

LAKE_LAYERS = Phase(
    "temperature", "Layers of different temperature",
    "Warm water above cold water, which decides where an inflow goes and what an outlet releases. TELEMAC-3D computes the layers from the weather, the temperatures of the inflows and a profile at the start.",
    (Step("layers-data", "Enter weather, inflow temperatures and the start profile",
          "Tick *Simulate layers of different temperature in 3D* on the page *Hydraulic simulation*, frame *Layers of different temperature (TELEMAC-3D)*. Select the weather series with wind speed and direction in the frame *Water temperature*. In the frame *Water temperature: in three dimensions*, enter how fast the light fades in the water (1.7 divided by the Secchi depth) and the temperatures at the start, from a thermistor chain or a profile from the boat. "
          "The inflow table needs dates and a temperature column for every inflow line, and an outlet that draws its water from a certain height needs the height of its opening in the layer of the liquid boundaries.",
          Action("settings", "stratification", "Open the layers"), done="layers-data"),
     Step("layers-run", "Run the layers in 3D",
          "Click *Submit* in the box *Unsteady 3D*. The run starts from the steady 2D result. Its evaluation shows the temperature over the height at the deepest place and of the water at every outlet, and compares the run with the thermistor chains of the case. Repeat it with more planes: where the boundary between the layers moves by less than the distance between two planes, the planes are sufficient.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="layers-run", jobs=("unsteady",), needs=("steady", "layers-data"))),
    goal=True)

LAKE_TURBID = Phase(
    "morphodynamics", "Turbid inflows and fine sediment",
    "A flood brings fine sediment into the lake. Where the lake becomes deep enough, the turbid water dives below the clear water and flows along the bed toward the dam. TELEMAC-3D with GAIA computes where it goes and where it settles.",
    (Step("turbid-data", "Enter the fine sediment of the inflows",
          "Switch on the sediment transport on the page *Morphodynamic simulation*, with one cohesive class for the fine sediment, its settling velocity and the bed shear stress below which it settles. Add the concentration of every inflow to the inflow table, in a column such as SSC [kg/m3]. The turbidity loggers, the water samples and the sediment traps of the survey provide these values. The turbid water is part of the simulation of the layers, so enter their data as well.",
          Action("settings", "morphodynamics", "Open the morphodynamics"), done="turbid-data"),
     Step("turbid-run", "Run the turbid inflow in 3D",
          "Submit the box *Unsteady 3D*. The evaluation shows the concentration at every inflow and outlet, the depth at which the turbid water dives below the clear water, and how much of the sediment settles in the lake and how much leaves through each outlet. Compare the mass that settles with that of the sediment traps.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="turbid-run", jobs=("unsteady",), needs=("steady", "layers-data", "turbid-data"))),
    goal=True)

LAKE_STRUCTURE = Phase(
    "structure-flow", "The flow at an intake or a spillway with OpenFOAM",
    "OpenFOAM resolves the surroundings of an intake, a spillway or a bottom outlet in three dimensions, as a part of the TELEMAC model. A whole lake is usually too large for it.",
    (replace(STRUCTURE_FLOW.steps[0],
             text="Tick *Simulate with OpenFOAM* at the top of the page *OpenFOAM*; its settings are locked until then. Draw a polygon around the structure as *Outline of the OpenFOAM model*: the model gets its inflows, its outflows and their water levels from the TELEMAC result where the water crosses the polygon. Leave at least ten water depths of the lake inside it. Select a cell size that divides every opening into at least eight cells (page *Mesh configuration*, frame *OpenFOAM lattice*)."),
     STRUCTURE_FLOW.steps[1],
     replace(STRUCTURE_FLOW.steps[2],
             text="Select *OpenFOAM* on the sub-tab *Mesh convergence*. The study repeats the run with coarser and finer cells and reports how much the result depends on them.")),
    goal=True)

RESERVOIR = Workflow(
    "reservoir", "III", "Reservoir and lake simulations",
    "Reservoirs and lakes, surveyed from a boat: the through-flow in 2D, floods, and layers of different temperature and turbid inflows in 3D with TELEMAC; OpenFOAM at an intake or a spillway.",
    fits="For lakes and reservoirs whose water cannot be waded and whose level is held by a dam or by the outflow of the lake. TELEMAC-2D computes water levels, floods and the paths of the through-flow, and TELEMAC-3D the layers of warm and cold water and the turbid inflows. For an estuary, the tide and the salt of the sea are not yet available.",
    phases=(LAKE_PREPARE, LAKE_FLOW, LAKE_FLOODS, LAKE_LAYERS, LAKE_TURBID, LAKE_STRUCTURE), plannable=True)

# -- IV. Fields and catchments -------------------------------------------------------------
# The user's design of 2026-12-11: layers, one estimated roughness that tells streets, buildings, fields, forest, rock, swamps and water apart, a base rain event, a very basic run, a survey that somebody can afford, then the defensible simulation, the mesh study, and a calibration only where the data suffice. The sediment belongs to the main steps and to every run (the user, 2026-12-23).

CATCHMENT_PREPARE = Phase(
    "prepare", "From the map to the survey",
    "A first, rough model of the catchment shows where the water runs off and where to measure. Skip to the measurements if you have them already.",
    (replace(GEODATA, text="The model needs a terrain model (GeoTIFF), the outline of the catchment, and the lines where the water leaves. The outline follows the drainage divide, or the edge of a field if only the field is simulated. "
             "Draw the layers in QGIS as GeoPackages in the reference system of the project, and select them in the case settings on the pages *Geodata* and *Liquid boundaries*. Draw the stretch that a gauge measures as an outflow line of its own. On the page *Mesh configuration*, tick *Hydrology mode*."),
     Step("land-cover", "Set the roughness of the land cover",
          "The plants, the tillage and the streets slow the runoff, not the grains of the soil. For one field, choose its cover. For a catchment, download the land cover: a satellite map tells fields, meadows, forest, bare ground, wetland and water apart, and OpenStreetMap adds streets, railways, buildings and paved ground. Each class gets an estimated roughness and a range for the calibration. Check the classes on the map, because a satellite map can mistake a meadow for a field.",
          Action("window", "hydrology-wizard:Land cover", "Open the Data wizard..."), done="roughness"),
     Step("soil", "Estimate the soil",
          "The soil decides how much of the rain runs off. Until it is measured, one texture class for the whole catchment, such as silt loam, or the textures of the global map SoilGrids are sufficient. Add an estimate of the water content before the storm on the tab *Initial moisture*.",
          Action("window", "hydrology-wizard:Soil", "Open the Data wizard..."), done="soil", before_data=True),
     Step("rain", "Choose a rain event",
          "One storm that produces runoff is sufficient for the first run: a design storm of the national meteorological agency, a record of a rain gauge, or a past storm from a download. Prefer a storm like those you expect to measure.",
          Action("window", "hydrology-wizard:Rain", "Open the Data wizard..."), done="rain", before_data=True),
     replace(BUILD, needs=("geodata", "land-cover", "soil", "rain"), done="hydrology-built",
             text="The preprocessing checks the layers and the data, generates a mesh of regular triangles and writes the input files of TELEMAC. Read the checkup table first: it names places where the terrain falls away across the outline, where water would leave in reality but not in the model."),
     Step("basic-run", "Run a basic simulation of the storm",
          "Submit the box *Hydrology*. The result shows where the runoff collects, which outflow lines take most of it, and how fast it arrives. This is all the survey planner needs. Do not interpret the volumes: nothing in this model is measured yet.",
          Action("tab", "hydraulics-hydrology", "Go to the simulation"), done="hydrology-run", jobs=("hydrology",), needs=("build",), before_data=True),
     replace(SURVEY_PLAN, needs_data=True,
             text="Select *Soil, rain and runoff* in the survey planner. It divides the catchment into parts of the same soil and land cover and plans as few measurements as each part needs: readings of the soil moisture, soil cores for the porosity and the texture, infiltration tests, a rain gauge, and a runoff station at each outflow line that matters. With sediment transport, it adds control points for a comparison of the terrain. The planner writes a map and a one-page factsheet for the field."),
     replace(SURVEY, needs_data=True,
             text="Take the soil cores and the infiltration tests on a dry day. Set up the rain gauge, the runoff stations and the moisture loggers before the season of the storms and leave them there, because a calibration needs at least one storm and a validation a second one. For the sediment, take water samples at the runoff station during the storm. Mark this step as done when the data of a storm are on your computer."),
     Step("measurements", "Enter the measurements",
          "Enter the measured soil in the soil table, the measured rain as the rain series, and the water content before the storm. Then enter the hydrograph or the runoff volume of every gauged outflow line on the tab *Measured runoff*, together with the sediment that left with the water. The infiltration tests give the range of the hydraulic conductivity for the calibration (columns ks_min and ks_max of the soil table).",
          Action("window", "hydrology-wizard:Measured runoff", "Open the Data wizard..."), done="runoff-records", needs=("survey",), needs_data=True)))

CATCHMENT_FLOW = Phase(
    "catchment-flow", "Runoff and sediment of the measured storm",
    "The model of the measured storm, made defensible: the measured soil and rain, the sediment, an adequate mesh, and a test against the measured runoff.",
    (Step("sediment", "Set up the sediment transport",
          "Runoff transports soil, and how much of it reaches the outlet is often the question. The *Sediment transport wizard* suggests grain classes, transport formulas and starting values for the soil of the case. The critical shear stress decides whether the soil erodes at all, and a texture class does not give it, so treat the first masses as an estimate. If only the water matters, switch the sediment transport off there.",
          Action("window", "sediment-wizard", "Open the Sediment transport wizard..."), done="sediment-decided"),
     replace(MODEL, title="Build the model of the measured storm", needs=("geodata", "land-cover", "measurements", "sediment"), done="storm-built-after-data",
             text="Build the model again, so that it has the measured soil, the measured rain and the sediment. Check the checkup table for soil zones without values, gaps in the rain, and a soil whose grain sizes do not fit the classes of the sediment transport."),
     Step("storm-run", "Simulate the measured storm",
          "Submit the box *Hydrology*. The report closes the water balance, writes the sediment budget, and compares the simulated with the measured hydrograph. A runoff volume that is too large points to a soil that infiltrates too little, and a peak that comes too early to a roughness that is too low.",
          Action("tab", "hydraulics-hydrology", "Go to the simulation"), done="storm-run-after-data", jobs=("hydrology",), needs=("model",)),
     replace(MESH_STUDY, needs=("storm-run",),
             text="The study repeats the storm on a series of finer and coarser meshes and compares the runoff volume, the peak, the highest water depth and, with sediment transport, the soil erosion and the sediment yield. The runoff often settles on a coarse mesh where the sediment does not. If the sediment does not settle at all, the result says where soil may erode, but not how much. Choose the mesh before the calibration."),
     replace(CALIBRATION, optional=True, needs_data=True, done="runoff-calibration", jobs=("calibration",),
             text="Only with a measured storm: the Bayesian calibration adjusts the hydraulic conductivity of the soil and the roughness of the land cover to the measured runoff. One hydrograph determines at most three values and one runoff volume a single one, and aXqua refuses more. Afterwards, use the tables with the calibrated values from the folder of the report as soil table and roughness table, and build the model again."),
     Step("sediment-calibration", "Calibrate the sediment",
          "Only with a measured sediment yield, and after the runoff, which moves the sediment. Tick *Calibrate the sediment instead of the runoff* in the box of the calibration. It adjusts the critical shear stress of the soil.",
          Action("tab", "calibration", "Go to the calibration"), done="sediment-calibration", jobs=("calibration",), needs=("calibration", "sediment"), optional=True, needs_data=True),
     Step("validation", "Validate with another storm",
          "Only with a second measured storm. Enter a name for it in the box *Validation with another storm* on the tab *Calibration & validation*: aXqua writes a second case with the calibrated soil and roughness. Enter the rain, the water content and the runoff of that storm there, build it and run it. The report compares the runoff. Without a second storm, the model is calibrated but not validated: say so when you report its results.",
          Action("window", "storm", "Go to the validation"), done="storm-validation", needs=("calibration",), optional=True, needs_data=True)))

CATCHMENT_RIVER = Phase(
    "river", "A river through the catchment",
    "A river that already has a discharge where it enters the model, and takes up the runoff and the sediment of the slopes.",
    (Step("river-lines", "Draw the river and give it its discharge",
          "Draw an inflow line where the river enters the catchment and an outflow line where it leaves. On the tab *River* of the Data wizard, enter the discharge of the inflow line or a hydrograph, and give the outflow line the outlet *normal depth*. Give the bed of the river a soil without infiltration, or the river loses water into it during the whole storm.",
          Action("window", "hydrology-wizard:River", "Open the Data wizard..."), done="river-lines"),
     Step("river-run", "Run the storm with the river",
          "Build the model again and submit the box *Hydrology*. The report lists the water and the bed load through every line: what leaves through the outflow line of the river minus what enters is the contribution of the catchment.",
          Action("tab", "hydraulics-hydrology", "Go to the simulation"), done="river-run", jobs=("hydrology", "preprocessing"), needs=("storm-run", "river-lines"))),
    goal=True)

CATCHMENT_WEATHER = Phase(
    "weather", "Several storms, wind and evaporation",
    "Storms that follow each other within hours, the wind on the water, and the evaporation by sun and heat.",
    (Step("weather-data", "Enter the weather",
          "Select or download the weather series on the tab *Wind and sun* of the Data wizard, and choose whether the wind acts on the water and how the evaporation is computed: from radiation, temperature, humidity and wind, or from a series. During a storm of a few hours, the evaporation is much smaller than the rain; it matters where water stands in depressions for a day or longer.",
          Action("window", "hydrology-wizard:Wind and sun", "Open the Data wizard..."), done="weather"),
     Step("storm-series", "Simulate several storms",
          "Storms that are a few hours apart belong in one rain series: enter it on the tab *Rain* of the Data wizard, build the model again and submit the box *Hydrology*. The soil does not dry in the model, so the second storm meets the soil that the first one left wet. Where days lie between two storms, simulate each with its own water content instead, in a case of its own.",
          Action("tab", "hydraulics-hydrology", "Go to the simulation"), jobs=("hydrology", "preprocessing"), needs=("storm-run",))),
    goal=True)

CATCHMENT_SCENARIOS = Phase(
    "scenarios", "Design storms and other land use",
    "What the model is for: the runoff and the erosion under a design storm, a wetter soil, or another use of the land.",
    (Step("scenario-case", "Write the case of the scenario",
          "Enter a name in the box *Validation with another storm*, for example the return period of a design storm: aXqua writes a case with the calibrated soil and roughness and an open rain. Without a calibration, copy the case file in a file manager and give the copy another folder for its results (*sim_dir*). Then change in it what the scenario changes: the design storm on the tab *Rain* of the Data wizard, the water content, or the cover of the fields. Mark this step as done when the case is ready.",
          Action("window", "storm", "Go to the box")),
     Step("scenario-run", "Run and compare the scenarios",
          "Build and run the case of the scenario, and compare its water balance and its sediment budget with those of the measured storm. Change one thing at a time. Values calibrated for one storm lie in the range of that storm: the further the scenario is from it, the less certain is its result.",
          Action("tab", "hydraulics-hydrology", "Go to the simulation"), jobs=("hydrology", "preprocessing"), needs=("storm-run", "scenario-case"))),
    goal=True)

CATCHMENT = Workflow(
    "catchment", "IV", "Agro-hydrologic and catchment simulations",
    "Rain, infiltration, runoff and soil erosion on fields and in catchments with TELEMAC: from the land cover and a first storm to a survey of the soil and the runoff, and to a model that is tested against a measured storm.",
    fits="For a field, a slope or a catchment whose runoff comes from rain that falls on it. The model simulates the surface runoff of single storms with infiltration after Green and Ampt. It does not simulate groundwater, flow through the soil or snow, so it does not fit the water balance of a season. For a river whose discharge is known, choose workflow I.",
    phases=(CATCHMENT_PREPARE, CATCHMENT_FLOW, CATCHMENT_RIVER, CATCHMENT_WEATHER, CATCHMENT_SCENARIOS), plannable=True)

# -- V. Ecohydraulics ----------------------------------------------------------------------
# The user's design of 2026-12-11: on the results of workflow I (habitat, stranding, restoration) or II and III (passability, swimming routes), with the routines of River Architect.

ECO_MODEL = Phase(
    "model", "The model and its discharges",
    "Fish need certain depths and velocities, and both change with the discharge. So the evaluation starts with a model you trust and simulates it at several discharges.",
    (Step("river-model", "Finish the model",
          "Open the case of workflow I for habitat, stranding or restoration in a river, or the case of workflow II or III for the way through a weir, a ramp, a fishway or a reservoir. Its steady simulation is the start of everything here. Depth and velocity decide about the habitat, so calibrate and validate the model first where you can. With a model that is not calibrated, compare two states of the river, and do not quote the areas themselves.",
          Action("tab", "hydraulics-telemac", "Go to the simulations"), done="eco-model", jobs=("steady", "openfoam-run")),
     Step("discharges", "Choose the discharges",
          "Enter at least five discharges on the tab *Discharges* of the window *Ecohydraulics*, from low flow to the highest discharge of interest, and closer together where bars and side channels begin to be flooded. For hydropeaking, include the low and the high discharge of the power plant.",
          Action("window", "ecohydraulics:Discharges", "Open Ecohydraulics..."), done="eco-discharges"),
     Step("series", "Simulate the discharges",
          "Click *Simulate the discharges*. The job starts each run from the nearest result and repeats it until the reach neither fills nor drains. A calibrated case uses its calibrated values. If a run does not become steady, look at its flow before you use it.",
          Action("window", "ecohydraulics:Discharges", "Open Ecohydraulics..."), done="eco-series", jobs=("discharge-series",), needs=("river-model", "discharges"))))

ECO_HABITAT = Phase(
    "habitat", "Habitat of fish",
    "How much suitable habitat the river offers to the lifestages of a fish, over the discharge, over a season, and under two flow regimes.",
    (Step("fish", "Choose the lifestages",
          "Tick the lifestages on the tab *Habitat*. aXqua knows brown trout, grayling and nase from publications. Their values come from other rivers, so ask a fish biologist whether they fit yours, and enter your own values as a table (*Own habitat values* in the case settings) where they do not.",
          Action("window", "ecohydraulics:Habitat", "Open Ecohydraulics..."), done="eco-fish"),
     Step("grain", "Draw the grain size of the bed",
          "Only for spawning grounds, which need gravel of the right size. Click *Draw* beside *Grain size of the bed*, draw polygons over the parts of the bed and enter the median grain size of each in millimeters. Without them, the spawning grounds are judged by depth and velocity alone, and are too large.",
          Action("window", "ecohydraulics:Habitat", "Open Ecohydraulics..."), done="eco-grain", optional=True),
     Step("habitat-area", "Evaluate the habitat",
          "Click *Evaluate the habitat*. The figure shows the suitable area over the discharge, and the map layers show where it is. Look at the map first: suitable places that are small and scattered, or far from the main channel, are worth less than their area says. aXqua does not know the shelter under banks, roots and stones, so judge that in the field.",
          Action("window", "ecohydraulics:Habitat", "Open Ecohydraulics..."), done="eco-habitat", needs=("series", "fish")),
     Step("regimes", "Compare two flow regimes",
          "Enter the low and the high discharge of the natural regime and those of the present or planned one, and evaluate again. For each regime the smaller of the two areas counts, because the fish have to live through both discharges. The grades were proposed in Switzerland for brown trout.",
          Action("window", "ecohydraulics:Habitat", "Open Ecohydraulics..."), done="eco-regimes", needs=("series", "fish"), optional=True)),
    goal=True)

ECO_STRANDING = Phase(
    "stranding", "Stranding during hydropeaking",
    "Where fish are trapped when a power plant reduces its discharge: in pools that are cut off, and on bars that fall dry too fast.",
    (Step("pools", "Find the pools that are cut off",
          "Enter the depth the fish needs to leave and the speed it can swim on the tab *Stranding*, and click *Evaluate the stranding*. The depth decides more than anything else how many pools are found, so name it with every result. The map layer shows each pool with the discharge at which it is cut off.",
          Action("window", "ecohydraulics:Stranding", "Open Ecohydraulics..."), done="eco-pools", needs=("series",)),
     Step("event", "Enter an event of the power plant",
          "Enter the low and the high discharge and how fast the discharge rises and falls, and click *Enter the event in the case*. aXqua writes the hydrograph as the inflow series of the case. A measured hydrograph of a gauge near the reach is better, because the wave of a power plant flattens on its way.",
          Action("window", "ecohydraulics:Stranding", "Open Ecohydraulics..."), done="hydrograph"),
     Step("event-run", "Simulate the event",
          "Click *Simulate the event* on the tab *Stranding*. The run has the calibrated values where the case is calibrated, and starts from the simulated discharge with which the event begins. The falling rate needs a result every minute or two; the evaluation says so if they are farther apart.",
          Action("window", "ecohydraulics:Stranding", "Open Ecohydraulics..."), done="eco-event-run", jobs=("unsteady",), needs=("river-model", "event")),
     Step("falling-water", "Evaluate the falling water",
          "Click *Evaluate the stranding* again. It now tells how much of the wetted area falls dry, how fast the level falls there, and how far the way to the water is. Larvae strand already at a few millimeters per minute. The most effective changes are a slower fall and a higher low discharge: enter another event and compare.",
          Action("window", "ecohydraulics:Stranding", "Open Ecohydraulics..."), done="eco-fall", needs=("event-run",))),
    goal=True)

ECO_PASSAGE = Phase(
    "passage", "The way upstream",
    "Whether fish find a way up the river, over a ramp, past a weir or through a fishway, and which place is the hardest.",
    (Step("route", "Choose the fish and its way",
          "Enter the fish, its body length and the fish region on the tab *Passage*. Take the weakest swimmer that has to pass, not the strongest. For a structure, click *Draw* beside *Start and target* and draw one line below it and one above it. Mark this step as done when the entries are right.",
          Action("window", "ecohydraulics:Passage", "Open Ecohydraulics...")),
     Step("structure-result", "Use the OpenFOAM result of a structure",
          "The jet of a weir and the pools of a fishway need the three-dimensional simulation of workflow II. Select its result under *Result*. The evaluation uses the velocity averaged over the depth, which hides fast layers near the surface.",
          Action("tab", "hydraulics-openfoam", "Go to OpenFOAM"), done="openfoam-run", jobs=("openfoam-run",), optional=True),
     Step("way", "Look for the way",
          "Click *Look for the way*. aXqua finds the route that takes the least strength, and names its hardest stretch with length, velocity and depth. Where it is passable near the bed only, the passage depends on a rough bed without gaps. In a natural river with large stones, fish rest in places that the model does not resolve, so the result is on the safe side.",
          Action("window", "ecohydraulics:Passage", "Open Ecohydraulics..."), done="eco-passage", needs=("river-model", "route"))),
    goal=True)

ECO_RESTORATION = Phase(
    "restoration", "Restoration measures",
    "What a gravel bank, a side channel or a removed embankment does for the fish, before it is built.",
    (Step("measures", "Draw the measures",
          "Click *Draw* beside *Measures* on the tab *Restoration*. Draw a polygon for each measure and enter by how much it raises or lowers the bed, or the level of the new bed. For gravel that is added, enter its grain size: the comparison says at which discharge it begins to move. Save the edits, and mark this step as done.",
          Action("window", "ecohydraulics:Restoration", "Open Ecohydraulics...")),
     Step("variant", "Write the case of the changed river",
          "Enter a name and click *New case with the measures*. aXqua changes the terrain, computes the volumes of fill and excavation, and writes a case with the settings and the calibrated values of the original, which stays as it is. New gravel or vegetation has another roughness: change it in the new case.",
          Action("window", "ecohydraulics:Restoration", "Open Ecohydraulics..."), done="eco-variant", needs=("measures",)),
     Step("variant-run", "Simulate the changed river",
          "Open the new case, build it, run its steady simulation and then the same discharges as before. Look at the mesh first: a side channel needs several cells across its width.",
          Action("window", "ecohydraulics:Discharges", "Open Ecohydraulics..."), done="eco-variant-run", jobs=("preprocessing", "steady", "discharge-series"), needs=("variant",)),
     Step("effect", "Compare before and after",
          "Click *Compare with the river before* in the new case. It shows the habitat of both states over the discharge and the pools that are cut off. A measure that adds habitat at one discharge can take it away at another, and it can create traps. Change the measures and repeat until both fit.",
          Action("window", "ecohydraulics:Restoration", "Open Ecohydraulics..."), done="eco-restoration", needs=("variant-run",))),
    goal=True)

ECOHYDRAULICS = Workflow(
    "ecohydraulics", "V", "Ecohydraulics",
    "Habitat, stranding risk during hydropeaking, the way upstream and restoration measures, evaluated for fish on the results of the other workflows.",
    fits="For questions about fish in a river, at a structure or in a reservoir that you have simulated with workflow I, II or III. The evaluation rests on the depth and the velocity of that model. It does not know the water temperature, the food, the shelter or the number of the fish: it says where fish could live and pass, not how many do.",
    phases=(ECO_MODEL, ECO_HABITAT, ECO_STRANDING, ECO_PASSAGE, ECO_RESTORATION))

#: The workflows in the order of the menu. One without phases is announced only.
WORKFLOWS: tuple[Workflow, ...] = (
    RIVER,
    STRUCTURES,
    RESERVOIR,
    CATCHMENT,
    ECOHYDRAULICS,
)


def get(key: str) -> Workflow:
    """The workflow *key*; also found by its numeral."""
    for workflow in WORKFLOWS:
        if str(key).strip().lower() in (workflow.key, workflow.numeral.lower()):
            return workflow
    raise WorkflowError(f"there is no workflow {key!r}", subject="workflow", remedy="The workflows: " + ", ".join(w.key for w in WORKFLOWS))
