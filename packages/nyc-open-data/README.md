# NYC Open Data connectors

Look up a New York City lot by address and get its zoning, street width, buildings, permits, recent sales and
landmark status, straight from the city's free data. MIT licensed. Python 3.10 or later, with nothing else to install
and no key needed.

```bash
pip install "git+https://github.com/ibuilder/massing#subdirectory=packages/nyc-open-data"
nyc-open-data site "3055 Perry Ave, Bronx"
```

```python
import nyc_open_data as nyc

lot = nyc.find_lots("3055 Perry Ave, Bronx")["exact"][0]
lot["zoning_districts"], lot["far_residential"], lot["far_affordable"]    # ['R6B'], 2.0, 2.4
nyc.frontage(lot)["roadway_width_ft"]                                     # 30.0
nyc.filings(near=(lot["lat"], lot["lon"]), new_buildings_only=True)       # what is being built nearby
```

## What it connects to

| Function | City dataset | Updated |
| --- | --- | --- |
| `find_lots`, `lot` | [PLUTO](https://data.cityofnewyork.us/d/64uk-42ks): size, zoning, floor area ratio, parking zone, flood | Quarterly |
| `zoning` | [Zoning tax lots](https://data.cityofnewyork.us/d/fdkv-4t4z) | Monthly |
| `streets_near`, `frontage` | [Street centerline](https://data.cityofnewyork.us/d/inkn-q76z): curb-to-curb width | Weekly |
| `buildings_on`, `buildings_near` | [Building footprints](https://data.cityofnewyork.us/d/5zhs-2jue): outline and roof height | Weekly |
| `filings` | [DOB NOW job filings](https://data.cityofnewyork.us/d/w9ak-ipjd) | Daily |
| `sales` | [Rolling sales](https://data.cityofnewyork.us/d/usep-8jbt): the last 12 months | Monthly |
| `landmarks` | [Landmarks and historic districts](https://data.cityofnewyork.us/d/ncre-qhxs) | As needed |

`site(bbl)` runs them all for one lot, apart from `sales` and the two "near" searches. `Client().query(dataset_id, where=...)` reads
any other dataset on the portal; wrap your values in `quote()`.

## Read this before relying on a number

- **Unknown is `None`.** The city often writes 0 for "not recorded", and those are removed. A 0 that comes back is real:
  no homes, an empty lot, or a floor area ratio of 0 for a use the district does not allow.
- **A failed feed raises an error.** `site` lists failures under `errors`, so an outage never looks like "no landmarks".
- **Large buildings are often filed under another address.** The Empire State Building, 350 5 Avenue, is filed as 338.
  `find_lots` returns those as `nearby`. Let a person choose.
- **Floor area ratios are the base district figures.** Special districts, overlays and split lots can change them.
- **Street width is curb to curb.** Zoning's "wide street" test uses the mapped width on the City Map instead.
- **Flood flags are true or absent.** A `False` means the lot file has no flag. Check the official flood map.
- **Filed construction cost is rarely usable.** Most recent new-building filings record $0.
- **Owner and applicant names are left out** of these functions' results on purpose. `Client().query` returns the city's
  rows as they are, names included.

This is data lookup, not a zoning analysis or legal advice. It is not affiliated with or endorsed by the City of New
York. Anonymous use is rate limited; a free [app token](https://dev.socrata.com/docs/app-tokens.html) in
`SOCRATA_APP_TOKEN` raises the limit.

## Tests

```bash
git clone https://github.com/ibuilder/massing
cd massing/packages/nyc-open-data
python tests/test_nyc_open_data.py
```

They run offline against rows read from the live portal on December 30, 2026.
