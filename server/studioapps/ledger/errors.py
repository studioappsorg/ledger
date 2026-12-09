"""Errors as RFC 9457 problem details (studioapps.common.problems)."""

from __future__ import annotations

import logging

from studioapps.common.problems import ProblemError, Problems, not_found

__all__ = ["ProblemError", "install", "not_found", "problems"]

problems = Problems("urn:ledgerstudio:problem:", logging.getLogger("studioapps.ledger"))
install = problems.install
