# GOV.UK accessibility tool audit (external benchmark)

An independent answer key for CIF's detection numbers: 142 accessibility barriers, one per page,
written by the UK Government Digital Service accessibility team.

- **Source:** https://github.com/alphagov/accessibility-tool-audit, commit `e9e4611` (repository
  archived since 2021), downloaded 2026-11-12.
- **Licence:** MIT, Crown Copyright (Government Digital Service). See `LICENSE`.
- **Copied unmodified:** `tests/` (the 142 test pages), `tests.json` (barrier list and the tools'
  2018 results), `example-pages/`, and the assets the pages load (`assets/javascript/`,
  `assets/stylesheets/tests.css`, `assets/test_images/`).
- **Left out:** their build toolchain (`assets/sass/`, `gulpfile.js`, `package.json`), which is
  never run.
- **Added by CIF:** `control/control.html`, the shared page template with no barrier. Violations
  that axe reports on the control page come from the template, not from a barrier, and are
  subtracted from every test page.

Run with `python -m cif.eval.govuk`. Pages are served locally, and every request to any other
host is blocked, so runs are offline and repeatable.
