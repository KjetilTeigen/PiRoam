# Contributing to PiRoam

Contributions are very welcome. PiRoam is built by and for people who work with
Wi-Fi, and it gets better every time someone shares a fix, a parser for a new
log line or an idea.

## Ways to help

- **Report a problem.** Open an issue. Say which iOS version, which computer
  (WLAN Pi, Mac or Linux) and what you expected to see.
- **Share log lines.** iOS changes its Wi-Fi log between versions. If PiRoam
  misses something, a few lines from a `--raw` log help a lot. Replace real
  BSSIDs, SSIDs and names before you post them.
- **Fix or add something.** Open a pull request. Small, focused changes are the
  easiest to review.
- **Improve the docs.** Clearer words in the README help everyone.

## Pull requests

1. Fork the repository and make a branch.
2. Set up and run the tests:

   ```bash
   python3.12 -m venv .venv && .venv/bin/pip install -e ".[ios,dev]"
   .venv/bin/python -m pytest
   ```

3. Add a test for a new parser or endpoint (see [tests](tests)).
4. Keep the dashboard plain HTML, CSS and JavaScript, with no libraries.
5. Open the pull request and describe what it changes and why.

## Your own work only

Send only code you wrote yourself, or code under a license that can be combined
with AGPL-3.0, with its source and license named. Do not copy code from closed
or commercial tools.

## License of contributions

PiRoam is licensed under the [GNU AGPL-3.0](LICENSE). By sending a contribution
you agree that it is published under the same license, so it stays free for
everyone.
