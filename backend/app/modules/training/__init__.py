"""The training domain: what an athlete's body can do, as the basis for training analysis.

A composition namespace of independent packages, like ``health``. Its first package,
``training_thresholds``, holds each athlete's dated thresholds (max, resting and threshold heart
rate, FTP, threshold pace and CSS) and answers which value is in force on a date. Training load is
built on top of it later.

The structure and import rules are in ``docs/developer-guide/module-structure.md``.
Importing this package pulls in nothing; reach for the sub-package you need.
"""
