"""The English catalogue holds every string the source marks for translation.

A project extends ``mvp_payments/locale/en/LC_MESSAGES/django.po`` to translate the package,
so a string wrapped for translation but missing from it cannot be translated. The test runs
``makemessages`` over a copy of the package and compares the result with the committed file.
Skipped where GNU gettext, which ``makemessages`` calls, is not installed.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "mvp_payments"
CATALOGUE = Path("locale/en/LC_MESSAGES/django.po")
UPDATE = (
    "cd mvp_payments && DJANGO_SETTINGS_MODULE=tests.settings PYTHONPATH=.. "
    "uv run django-admin makemessages -l en --no-location"
)

pytestmark = pytest.mark.skipif(
    shutil.which("xgettext") is None, reason="GNU gettext is needed to extract strings"
)


def without_creation_date(catalogue: Path) -> list[str]:
    """The catalogue's lines, less the header line that changes on every run."""
    return [
        line
        for line in catalogue.read_text().splitlines()
        if not line.startswith('"POT-Creation-Date:')
    ]


def test_the_committed_catalogue_matches_the_source(tmp_path):
    copy = tmp_path / "mvp_payments"
    shutil.copytree(PACKAGE, copy, ignore=shutil.ignore_patterns("__pycache__"))

    # Every argument is fixed by this module.
    subprocess.run(  # noqa: S603
        # -P keeps the working directory off the path: its stripe/ would hide the SDK.
        [sys.executable, "-P", "-m", "django", "makemessages", "-l", "en", "--no-location"],
        cwd=copy,
        env={
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "tests.settings",
            "PYTHONPATH": str(ROOT),
        },
        capture_output=True,
        check=True,
    )

    assert without_creation_date(copy / CATALOGUE) == without_creation_date(
        PACKAGE / CATALOGUE
    ), f"The catalogue is out of date. Update it with: {UPDATE}"
