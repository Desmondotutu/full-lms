"""Deprecated alias for ``seed_demo_data`` (P3 item 9).

The seed was renamed when the platform settled on single-tenant; this
command name stays so CI, nightly scripts, and muscle memory keep
working. New invocations should use ``seed_demo_data``.
"""
from academic.management.commands.seed_demo_data import Command as _SeedDemoDataCommand


class Command(_SeedDemoDataCommand):
    help = (
        "Deprecated alias for seed_demo_data. "
        + (_SeedDemoDataCommand.help or "")
    )
