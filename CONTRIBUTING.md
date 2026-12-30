# Contributing

Start with `python -m pip install -e .` in a virtual environment and run
`python -m unittest discover -s tests -v`. Please use fictional inputs only.

A useful contribution is one small, well-defined reconciliation rule, a
minimal example of the expected result, or a documentation improvement.
For a new rule, describe the accounting assumption, the smallest report
that should pass, one that should fail and how the finding helps an operator.
Include tests for reversed input order, multiple currencies and any changed
CLI exit status. Keep currency conversion and source-system adapters outside
the core. Treat v1 data shapes, finding codes and CLI exit codes as public
interfaces. Propose breaking changes in an issue before implementing them.
