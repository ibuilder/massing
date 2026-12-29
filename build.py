"""Build the IFC models: three complete ones and two with the services alone. Needs Massing's aec_data on PYTHONPATH (see README)."""
import sys, pathlib
from ondine import model
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs/ifc"); out.mkdir(parents=True, exist_ok=True)
for name, title in model.MODELS.items():
    m = model.make(name); model.save(m, str(out / f"{name}.ifc"), title); print(name, len(m.by_type("IfcElement")), "elements")
    if name in model.SYSTEMS: n, t = model.SYSTEMS[name]; model.systems_only(m); model.save(m, str(out / f"{n}.ifc"), t, settle=False); print(n, len(m.by_type("IfcElement")), "elements")
