"""Scenario commands shared by the Plan and the Projection.

New Scenario, Manage Scenarios, and the scenario events (Add Estimate, Alter, and
Suppress) act the same way in both views, which show the same scenario. A view that
mixes these in supplies the saved scenario it shows (``_selected_scenario``, ``None``
for the Base scenario), the range a new scenario starts with
(``_new_scenario_range``), and where to say that a saved scenario is needed
(``_say_scenario_needed``). It calls ``_enable_scenario_events`` when the scenario it
shows changes.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import Scenario
from ...gen.services import SuppressScenarioSchedule
from ..planning_context import baseline_scenario

if TYPE_CHECKING:
    from ._base import BaseView as _View
else:
    _View = object

__all__ = ["ScenarioEvents"]

NEEDS_SAVED_SCENARIO = (
    "Select a saved scenario first; Base scenario itself is never modified by scenario events."
)


class ScenarioEvents(_View):
    """The scenario commands for a view (a BaseView) that shows one scenario at a time."""

    def _selected_scenario(self) -> Scenario | None:
        raise NotImplementedError

    def _new_scenario_range(self) -> tuple[date | None, int]:
        raise NotImplementedError

    def _say_scenario_needed(self, text: str) -> None:
        raise NotImplementedError

    def _enable_scenario_events(self) -> bool:
        """Grey out the scenario events for the Base scenario; True if they apply."""
        enabled = self.db is not None and self._selected_scenario() is not None
        self.enable_commands(
            add_estimate=enabled, alter_baseline=enabled, suppress_baseline=enabled
        )
        return enabled

    def _on_new_scenario(self, _button) -> None:
        if self.db is None:
            return
        from ..dialogs.scenario_dialog import SaveScenarioDialog

        start, years = self._new_scenario_range()
        base = baseline_scenario(self.manager, self.db)
        scenario = Scenario.derived_from_base(base.assumptions, start=start, years=years)
        SaveScenarioDialog(self.get_root(), self.db, scenario).present()

    def _on_manage_scenarios(self, _button) -> None:
        """The scenario manager; the view redraws as it saves."""
        if self.db is None:
            return
        from ..dialogs.scenario_manager_dialog import ScenarioManagerDialog

        ScenarioManagerDialog(self.get_root(), self.db, self.manager).present()

    def _require_scenario(self) -> Scenario | None:
        selected = self._selected_scenario()
        if selected is None:
            self._say_scenario_needed(NEEDS_SAVED_SCENARIO)
        return selected

    def _on_add_estimate(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        ScenarioScheduleDialog(self.get_root(), self.db, scenario).present()

    def _on_alter_schedule(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioSchedulePickerDialog

        ScenarioSchedulePickerDialog(
            self.get_root(),
            self.db,
            "Alter baseline in scenario",
            "Alter…",
            self._edit_baseline_schedule,
        ).present()

    def _edit_baseline_schedule(self, schedule) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        current = next(
            (
                item
                for item in scenario.effective_schedule_overrides
                if item.source_schedule == schedule.handle
            ),
            None,
        )
        ScenarioScheduleDialog(
            self.get_root(),
            self.db,
            scenario,
            source=schedule,
            current=current,
        ).present()

    def _on_suppress_schedule(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioSchedulePickerDialog

        ScenarioSchedulePickerDialog(
            self.get_root(),
            self.db,
            "Suppress baseline in scenario",
            "Suppress",
            self._suppress_baseline_schedule,
        ).present()

    def _suppress_baseline_schedule(self, schedule) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        try:
            book_server(self.db).suppress_scenario_schedule(
                SuppressScenarioSchedule(scenario.handle, schedule.handle)
            )
        except ApiError:
            # The schedule or scenario is gone; the refresh shows what is left.
            pass
