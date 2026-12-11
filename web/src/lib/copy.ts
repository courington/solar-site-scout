// Fixed wording the page must always show (SPEC.md, Frontend Behavior and Boundaries).
// The exact attribution each dataset wants is still Open Question 3; this follows the dataset cards.

const CC_BY_SA = 'https://creativecommons.org/licenses/by-sa/4.0/'
const CC_BY = 'https://creativecommons.org/licenses/by/4.0/'

export const CAVEAT =
  'Screening only. Cells are about 10 km across, terrain is a 30 m surface model, development is inferred ' +
  'from nighttime light, and nothing here reflects grid capacity, land ownership or permitting.'

export interface Source {
  name: string
  url: string
  credit: string
  license: string
  licenseUrl: string
}

export const SOURCES: readonly Source[] = [
  {
    name: 'Copernicus DEM (Major TOM Core-DEM)',
    url: 'https://huggingface.co/datasets/Major-TOM/Core-DEM',
    credit:
      'Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH, ' +
      'provided under COPERNICUS by the European Union and ESA; all rights reserved.',
    license: 'CC BY-SA 4.0',
    licenseUrl: CC_BY_SA,
  },
  {
    name: 'VIIRS nighttime light (Major TOM Core-VIIRS-Nighttime-Light)',
    url: 'https://huggingface.co/datasets/Major-TOM/Core-VIIRS-Nighttime-Light',
    credit: 'Annual VIIRS nighttime lights by the Earth Observation Group, Colorado School of Mines.',
    license: 'CC BY 4.0',
    licenseUrl: CC_BY,
  },
  {
    name: 'Sentinel-2 (Major TOM Core-S2L2A)',
    url: 'https://huggingface.co/datasets/Major-TOM/Core-S2L2A',
    credit: 'Contains modified Copernicus Sentinel-2 data.',
    license: 'CC BY-SA 4.0',
    licenseUrl: CC_BY_SA,
  },
  {
    name: 'Major TOM (Core-S2RGB-SigLIP)',
    url: 'https://huggingface.co/datasets/Major-TOM/Core-S2RGB-SigLIP',
    credit: 'SigLIP embeddings of Sentinel-2 imagery and the Major TOM grid, from ESA Φ-lab.',
    license: 'CC BY-SA 4.0',
    licenseUrl: CC_BY_SA,
  },
]
