# Contributing to ADSB Aircraft Tracker

Thank you for your interest in contributing to the ADSB Aircraft Tracker Home Assistant integration!

## Development Setup

1. **Clone the repository**
   ```bash
   git clone https://github.com/hook-365/adsb-aircraft-tracker.git
   cd adsb-aircraft-tracker
   ```

2. **Development Environment**
   - Home Assistant 2023.7 or newer
   - Python 3.11+
   - ADSB feeder (dump1090/tar1090) for testing

3. **Installation for Development**
   - Copy the `custom_components/adsb_aircraft_tracker/` directory to your Home Assistant `custom_components/` folder
   - Restart Home Assistant
   - Add the integration through Settings → Devices & Services

## Code Style

- Follow PEP 8 Python style guidelines
- Use type hints where possible
- Add docstrings for all functions and classes
- Keep functions focused and well-named

## Testing

Automated tests live in `tests/` and run on every push and pull request
(the **Tests** workflow). They need no feeder and no network: a fake feeder
in `tests/conftest.py` serves a handful of made-up aircraft.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

- `tests/test_logbook.py` and `tests/test_units.py` test those modules on
  their own; `tests/test_integration.py` sets the integration up inside a
  test Home Assistant and checks the sensors, options and logbook file
- A change in behaviour should come with a test; a bug fix with a test that
  fails without the fix
- Never commit real feeder data: positions give away where the receiver is

By hand, on top of that:

- Test with actual ADSB data when possible
- Verify military detection accuracy with known military aircraft
- Test configuration changes through the UI
- Check that database loading works reliably

## Submitting Changes

1. **Fork the repository** on GitHub
2. **Create a feature branch** from `main`
   ```bash
   git checkout -b feature/my-new-feature
   ```
3. **Make your changes** with clear, focused commits
4. **Test thoroughly** with your Home Assistant setup — pull requests
   automatically run the tests, Hassfest and HACS validation, and all must pass
5. **Update documentation** if needed (README.md, release notes)
   and add a line for user-visible changes under **Unreleased** in
   `CHANGELOG.md` — that section becomes the next release's notes

Releases: `scripts/release.sh X.Y.Z [--push]` is the only way the version changes — it writes `manifest.json` and `const.py` (`INTEGRATION_VERSION`) together, turns the `CHANGELOG.md` **Unreleased** section into the version entry and the GitHub release notes, commits and tags; CI (`version-check`) fails if they ever differ. Never edit either by hand.
6. **Submit a Pull Request** with:
   - Clear description of changes
   - Why the change is needed
   - How it was tested

## Issues and Bug Reports

When reporting issues, please include:
- Home Assistant version
- Integration version
- ADSB feeder type (dump1090, tar1090, etc.)
- Relevant log entries from Home Assistant
- Steps to reproduce the issue

## Database and Detection

- **Aircraft Database**: [tar1090-db](https://github.com/wiedehopf/tar1090-db)'s `aircraft.csv.gz`, downloaded at runtime and parsed in `coordinator.py`. It fills in registration, type, year and owner for every aircraft; its military flag is the military database
- **Detection Logic**: Database-only approach for accuracy
- **No Pattern Matching**: Intentionally removed to prevent false positives
- **Notable Aircraft** (police, air ambulance, government, firefighting, coast guard): hex-code matches against [plane-alert-db](https://github.com/sdr-enthusiasts/plane-alert-db), parsed in `notable.py`. It is ODbL-licensed: download it at runtime, never commit a copy to this repository

## Code of Conduct

- Be respectful and inclusive
- Focus on constructive feedback
- Help create a welcoming environment for all contributors

## Questions?

- Open an issue for bugs or feature requests
- Check existing issues before creating new ones
- Be specific and provide context

Thank you for contributing! 🛩️