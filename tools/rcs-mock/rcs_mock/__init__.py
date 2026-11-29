"""Hikrobot RCS-2000 V4.4 protocol mock.

This package is a *protocol harness*, not a production adapter. It speaks the
RCS HTTP/JSON surface described in the vendor document so that a future
FactoryFlow adapter can be developed and contract-tested without real AGV/RCS
hardware.

It deliberately has no database and never touches FactoryFlow's stock ledger.
"""

__version__ = "0.1.0"
