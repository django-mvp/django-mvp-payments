# Contributing to django-mvp-payments

## Recording a change

Changes are recorded as a file in `changelog.d/`, not as an edit to `CHANGELOG.md`. Run `uvx --from "scriv[toml]" scriv create` and describe the change under a heading such as `### Added`, `### Changed` or `### Fixed`. Releasing collects the files into `CHANGELOG.md`.

The rules every change follows are in [CONSTITUTION.md](CONSTITUTION.md), and the standards for tests, documentation and code are in [docs/contributing/standards/](docs/contributing/standards/).

## Adding or changing text a person reads

Every string a person reads is wrapped for translation, and `mvp_payments/locale/en/LC_MESSAGES/django.po` holds them all, so a project can translate the package by extending that catalogue. After adding, changing or removing such a string, update the catalogue and commit it with the change:

```console
cd mvp_payments && DJANGO_SETTINGS_MODULE=tests.settings PYTHONPATH=.. uv run django-admin makemessages -l en --no-location
```

`TestTheEnglishCatalogue` in `tests/test_app.py` fails while the committed catalogue differs from what that command writes. It needs GNU gettext installed and is skipped without it.
