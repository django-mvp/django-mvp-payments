### Changed

- A draft pull request, and one that changes only documentation or a release, no longer runs the test suite. A change to the code or its configuration still does. A failure of the tests on `main` opens an issue, and a lock file conflict between `main` and an open pull request is resolved automatically.
