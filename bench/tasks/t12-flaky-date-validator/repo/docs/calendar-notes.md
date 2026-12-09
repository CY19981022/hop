# Calendar module notes

1. Dates are exchanged as YYYY-MM-DD strings; time-of-day and zone are out of scope for this module.
2. Validation must be pure and fast: no network, no locale lookups, no global state.
3. Input comes from CSV imports and web forms, so surrounding whitespace is NOT tolerated; reject it.
4. Month and day numbers are always zero padded to two digits, years to four digits.
5. The validator returns a bool and never raises for malformed text; callers log rejects themselves.
6. Historic dates before 1900 are not expected; the importer filters them before calling the validator.
7. The nightly CI job runs the whole suite with a random seed per run and prints the seed on failure.
8. When a seeded test fails, rerun with TEST_SEED=<value> to get the same inputs again.
9. Performance budget: a million validations per second on a laptop core; avoid regexes with backtracking.
10. Error reporting for rejected rows lives in importer/report.py, not in this module.
11. Contributors: keep the public surface to is_valid_date; helpers stay private (leading underscore).
12. Documentation for the CSV column conventions is in docs/csv-columns.md (separate file).
13. Do not add third-party dependencies; the validator is vendored into several services.
14. Type hints are required on public functions; run the project linters before pushing.
15. Release notes for this module are collected under the 'dates' heading in CHANGELOG.md.
16. Dates are exchanged as YYYY-MM-DD strings; time-of-day and zone are out of scope for this module.
17. Validation must be pure and fast: no network, no locale lookups, no global state.
18. Input comes from CSV imports and web forms, so surrounding whitespace is NOT tolerated; reject it.
19. Month and day numbers are always zero padded to two digits, years to four digits.
20. The validator returns a bool and never raises for malformed text; callers log rejects themselves.
21. Historic dates before 1900 are not expected; the importer filters them before calling the validator.
22. The nightly CI job runs the whole suite with a random seed per run and prints the seed on failure.
23. When a seeded test fails, rerun with TEST_SEED=<value> to get the same inputs again.
24. Performance budget: a million validations per second on a laptop core; avoid regexes with backtracking.
25. Error reporting for rejected rows lives in importer/report.py, not in this module.
26. Contributors: keep the public surface to is_valid_date; helpers stay private (leading underscore).
27. Documentation for the CSV column conventions is in docs/csv-columns.md (separate file).
28. Do not add third-party dependencies; the validator is vendored into several services.
29. Type hints are required on public functions; run the project linters before pushing.
30. Release notes for this module are collected under the 'dates' heading in CHANGELOG.md.
31. Dates are exchanged as YYYY-MM-DD strings; time-of-day and zone are out of scope for this module.
32. Validation must be pure and fast: no network, no locale lookups, no global state.
33. Input comes from CSV imports and web forms, so surrounding whitespace is NOT tolerated; reject it.
34. Month and day numbers are always zero padded to two digits, years to four digits.
35. The validator returns a bool and never raises for malformed text; callers log rejects themselves.
36. Historic dates before 1900 are not expected; the importer filters them before calling the validator.
37. The nightly CI job runs the whole suite with a random seed per run and prints the seed on failure.
38. When a seeded test fails, rerun with TEST_SEED=<value> to get the same inputs again.
39. Performance budget: a million validations per second on a laptop core; avoid regexes with backtracking.
40. Error reporting for rejected rows lives in importer/report.py, not in this module.
41. Contributors: keep the public surface to is_valid_date; helpers stay private (leading underscore).
42. Documentation for the CSV column conventions is in docs/csv-columns.md (separate file).
43. Do not add third-party dependencies; the validator is vendored into several services.
44. Type hints are required on public functions; run the project linters before pushing.
45. Release notes for this module are collected under the 'dates' heading in CHANGELOG.md.
