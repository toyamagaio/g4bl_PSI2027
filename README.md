# PSI test simulation (draft)

Python 3.8+ (Linux), G4beamline 3.06 intended. No extra Python dependencies.

```sh
export G4BL=/data/sdd/G4beamline-3.06/bin/g4bl
python3 exec_PSI.py --dry-run --nevent 1000
python3 exec_PSI.py --nevent 1000
python3 exec_PSI.py --mode t0 --jobs 4 --nevent 10000
python3 exec_PSI.py --mode beam --jobs 4
python3 exec_PSI.py --mode geometry --jobs 4
python3 exec_PSI.py --mode vd --jobs 2
```

Edit `DEFAULT` or import `run` and `scan`:

```python
from exec_PSI import run, scan
run(label='thin_T0', scinti1_t=0.2, nevent=10000)
scan({'bmom': [28, 30, 32], 'shield_on': [0, 1]},
     fixed={'scinti1_t': 0.2, 'nevent': 100000}, jobs=3, label='momentum')
```

Every attempt receives a new run number. `runs/runs.csv` is the master log; `parameters.json`, expanded `input.in`, log and ROOT file are stored per run. `DRY_RUN` reserves a number but does not execute G4BL. `DONE` means exit code 0 and a nonempty ROOT file, not physics or geometry validation. `FAILED` records unsuccessful execution. Hard termination can leave a stale `RUNNING`/`QUEUED` entry. Locking assumes a local Linux filesystem. Parallel run numbers reflect reservation order, not scan order. Use an explicit `seed` to reproduce a random stream. EventID is local to each run; use (runnumber, EventID) as a composite key.

Visual inspection (from a dry-run directory, not an existing production directory):

```sh
cd runs/run000001
$G4BL input.in viewer=best
```

Use `/run/beamOn 10` at the Geant4 idle prompt if needed. Check overlap warnings in g4bl.log. Do not use visual mode as a production run.

## Geometry and physics assumptions

All dimensions in mm; momentum in MeV/c; sigmaXp/Yp are dimensionless slopes. Target front is z=0. Beam starts at z=-451 just before the Kapton beam window. Its phase space is assumed at that location. `beam_rate_Hz` is metadata only; no pile-up or RF/time structure is modeled. The beam is Gaussian with zero position-angle correlations; the momentum spread remains 0.51 MeV/c in the example momentum scan.

The PDF specifies a 400 x 400 mm target, incompatible with the 100 mm shield and simplified chamber. The default is an explicitly provisional 40 x 40 x 0.5 mm Al target. Replace these values with the actual material and dimensions. Scinti1 is 3 mm per PDF; it may stop most of the muons. Scan T0 thickness early.

Chamber is approximated as an 800 mm long stainless-steel cylinder with 110 mm inner radius, 3 mm wall, upstream Al window, downstream open port. Exact ports, flanges, target support, NC, detector housings and J-PARC/new geometry variants are not modeled. Chamber-off removes vacuum and chamber window/walls, so it is not a pure wall-only comparison. Air fills the world outside the chamber. Shield has Al front/back films, Al-coated Mylar at +/-x and solid +/-y panels. Detector positions other than VD x=100 and z=10 are provisional. VD is a scoring volume, not a physical TES/SDD detector response model. Thin films require a dedicated tracking/geometry accuracy check. The default physics list is QGSP_BERT; validate muonic X-ray yields and muon capture, thresholds and secondary transport before using absolute efficiencies.

Output: BeforeTarget/AfterTarget and VD crossing ntuples, Target, Scinti1/2/3 and SSBthin/thick energy deposition ntuples, MuonLoss loss ntuple (not automatically a stopping classification). No ROOT analysis script is included. No actual G4BL binary was available in the authoring environment; Python orchestration was tested with a mock executable, not the physics engine.
