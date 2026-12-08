"""The breadlet (plug-in) registry."""

from ._breadlets import (
    BREADLET_KINDS,
    ENTRY_POINT_GROUP,
    SETUP,
    BreadletOption,
    BreadletOptionError,
    LoadProblem,
    asked_options,
    month_end,
    month_start,
)
from ._import_state import (
    ImportLimit,
    current_import_limit,
    last_import_date,
    limited_import,
    remember_import_source,
    remembered_import_source,
)
from ._manager import DASHBOARD, EXPORTER, IMPORTER, REPORT, Plugin, PluginManager
from ._store import (
    AddedPackage,
    BreadletPackageError,
    add_package,
    added_packages,
    remove_package,
    store_location,
)

__all__ = [
    "AddedPackage",
    "BREADLET_KINDS",
    "BreadletPackageError",
    "add_package",
    "added_packages",
    "remove_package",
    "store_location",
    "BreadletOption",
    "BreadletOptionError",
    "DASHBOARD",
    "ENTRY_POINT_GROUP",
    "LoadProblem",
    "asked_options",
    "month_end",
    "month_start",
    "EXPORTER",
    "IMPORTER",
    "ImportLimit",
    "current_import_limit",
    "last_import_date",
    "limited_import",
    "REPORT",
    "SETUP",
    "Plugin",
    "PluginManager",
    "remember_import_source",
    "remembered_import_source",
]
