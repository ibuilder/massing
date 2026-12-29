# Ondine and Benthos Station

A concept for a 6,000 m research submarine (Ondine) and the 4,000 m seabed station it docks at (Benthos Station). The models are IFC4, built through [Massing](https://github.com/ibuilder/massing).

**This is a concept, not a design anyone could build from.** Simple formulas set the sizes. Nothing here has had finite-element analysis, model tests, a nuclear review or a classification society.

## What is here

| Path | What it holds |
| --- | --- |
| `docs/` | The website: 3D overview, IFC viewer and PDF drawing viewer. It works offline apart from the web font |
| `docs/ifc/` | Three IFC4 models: submarine, station, and both docked |
| `docs/drawings/` | 14 A3 sheets as PDF, singly and as `drawing-set.pdf` |
| `ondine/model.py` | Generates the models |
| `ondine/naval.py` | Weight, trim, pressure, speed, control and power sums |
| `tests/` | 48 checks on the sums and the models, plus a browser run of every page |

## Turn on the website

1. Settings > General > Change visibility > Public. GitHub's free plan needs this for Pages.
2. Settings > Pages > Deploy from a branch > `main`, folder `/docs`.

It will appear at `https://ibuilder.github.io/ondine/`.

To see it on your own computer: `python -m http.server -d docs`, then open `http://localhost:8000`.

## Rebuild and test

```sh
git clone https://github.com/ibuilder/massing
pip install -r requirements.txt
export PYTHONPATH=massing/services/data/src
python build.py            # docs/ifc
python tools/export.py     # docs/model.json for the overview page
python draw.py             # docs/drawings, about two minutes
python -m pytest           # sums and models
python tests/browser.py    # needs Chrome
```

The same source always gives byte-identical IFC files, and a part keeps its GlobalId in every file it appears in.

## What the tests check

- Every pressure vessel has a factor of at least 1.5 on yield and on buckling.
- The submarine floats level and upright, fits its foam, and still rises with one sphere flooded and its ballast and pods released.
- It reaches 14 knots, holds across a half-knot current, and keeps control in all six directions with any one thruster lost.
- The station runs on any one power source with 10% to spare, and stays connected if any one sphere is shut.
- The IFC files are schema-valid, closed solids, with a material on every part and no unplanned collisions.
- The submarine can come straight down onto the dock, and a person can walk every route between spheres.
- The website loads all three models and all 14 sheets, on a desktop and a phone, without errors.

## Known open issues

- If an end sphere floods, the boat rises tilted by about 63 degrees.
- Sphere joints, hatches, windows and fatigue have not been analyzed.
- A 6 m titanium sphere with a 180 mm wall is far beyond the crewed spheres built for full ocean depth.
- No seabed reactor of this kind exists. Power, cooling and licensing figures are assumptions.
- Guards and shields need impact tests.

## Protection

Ondine carries no weapons. It relies on depth, speed, quiet, early warning, a smooth skin, guarded propulsors and bow bars. Nothing shocks animals or blasts sound at them.

## Credits

The idea was inspired by the television series seaQuest DSV. The shapes and names here are original, and the project has no link to the series or its owners. MIT license. Bundled libraries keep their own licenses in `docs/vendor/`.
