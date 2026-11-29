"""
Project management ``utils`` endpoints (BOQ / budgeting, planning & forecasting)
on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched with ``<key>_search``.
  * planning lists are the company of ``?project=<code>`` (or ``company_id``); a
    project outside the caller's locations, or a missing parent id, is a 400.
"""
import uuid

from project_management.models import Project, ProjectType
from project_management.planning_and_forecasting.models import Calendar
from snapshot.models import LocationModelSnapshot

from .base import PlanningAPITestBase

P = "/api/project-management/"
PMU = P + "project-management-utils/"
BOQ_PK = "999999"           # BOQHeader / BOQHeaderLineItem use integer keys


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


# Every parent id a dependent list may need; extra params are ignored by the rest.
PARENTS = {
    "boq_header_pk": BOQ_PK,
    "boq_header_line_item_pk": BOQ_PK,
    "item_category_pk": str(uuid.uuid4()),
    "item_subcategory_pk": str(uuid.uuid4()),
    "boq_budgeting_header_pk": str(uuid.uuid4()),
    "boq_budgeting_header_id": str(uuid.uuid4()),
    "project_schedule_id": str(uuid.uuid4()),
    "schedule_id": str(uuid.uuid4()),
    "budget": str(uuid.uuid4()),
    "portfolio_id": str(uuid.uuid4()),
    "meeting_id": str(uuid.uuid4()),
}


class ProjectManagementUtilsMetadataTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name="Building")
        self.project = Project.objects.create(project_code="PM-PRJ-01", project_type=self.project_type,
                                              project_name="Tower One", short_name="T1",
                                              project_location=self.location_01)
        far_away = LocationModelSnapshot.objects.create(reference_id="99", company_reference_id="1",
                                                        location_name="Far Away")
        Project.objects.create(project_code="PM-PRJ-FAR", project_type=self.project_type,
                               project_name="Elsewhere", short_name="EW", project_location=far_away)
        for i in range(25):
            Calendar.objects.create(company=self.company_01, name=f"Calendar {i:02d}")

    def get(self, path, **params):
        return self.client.get(path, params)

    @property
    def co(self):
        return str(self.company_01.pk)

    # ── contract, in depth ────────────────────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get(P + "budget-planning/budgets/utils/", static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"status", "version_type", "budget_class_choice", "companies"})

    def test_no_flags_returns_nothing(self):
        r = self.get(P + "planning/schedules/utils/", project="PM-PRJ-01")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data, {})

    def test_planning_lists_resolve_the_company_from_the_project(self):
        path = P + "resource-planning/resources/utils/"
        r = self.get(P + "planning/schedules/utils/", calendars="true", project="PM-PRJ-01")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["calendars"]["count"], 25)
        self.assertEqual(len(r.data["calendars"]["results"]), 20)
        self.assertIn("calendars_page=2", r.data["calendars"]["next"])
        r = self.get(path, calendar="true", company_id=self.co, calendar_search="Calendar 07")
        self.assertEqual([c["name"] for c in r.data["calendar"]["results"]], ["Calendar 07"])

    def test_a_project_outside_the_users_locations_is_a_400(self):
        r = self.get(P + "planning/schedules/utils/", calendars="true", project="PM-PRJ-FAR")
        self.assertEqual(r.status_code, 400, r.data)

    def test_list_flag_without_company_or_project_is_a_400(self):
        for path, flag in [(P + "planning/schedules/utils/", "calendars"),
                           (P + "budget-planning/versions/utils/", "cost_center"),
                           (PMU + "boq-header/utils/", "projects")]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path, **{flag: "true"}).status_code, 400)

    def test_dependent_lists_need_their_parent(self):
        for path, flag in [(P + "planning/schedules/utils/", "schedule_task"),
                           (P + "budget-planning/cashflow/utils/", "versions"),
                           (P + "stakeholders/escalations/utils/", "decision_logs"),
                           (PMU + "boq-budgeting-line/utils/", "items")]:
            with self.subTest(path=path):
                r = self.get(path, **{flag: "true", "company_id": self.co})
                self.assertEqual(r.status_code, 400, r.data)

    def test_boq_projects_keep_the_serializer_shape(self):
        r = self.get(PMU + "boq-header/utils/", projects="true", company_id=self.co)
        self.assertEqual([p["project_code"] for p in r.data["projects"]["results"]], ["PM-PRJ-01"])

    def test_capacity_utils_still_report_the_projects_company(self):
        r = self.get(P + "resource-planning/capacity/utils/", project="PM-PRJ-01")
        self.assertEqual(r.data, {"company_id": self.co})

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        PMU + "boq-header/utils/": ["projects", "project_works"],
        PMU + "boq-budgeting-header/utils/": ["projects", "boq_headers", "boq_header_items"],
        PMU + "boq-budgeting-line/utils/": [
            "item_category", "projects", "units", "item_sub_category", "items", "boq_headers",
            "boq_header_line_items", "boq_budgeting_headers", "boq_budgeting_versions"],
        P + "planning/calendars/utils/": [],
        P + "planning/projects/utils/": ["programs", "business_units", "categories", "strategic_goals"],
        P + "planning/schedules/utils/": ["calendars", "programs", "schedule_task"],
        P + "planning/scope/utils/": ["parent_scope_items"],
        P + "resource-planning/resources/utils/": [
            "locations", "employees", "department", "uom", "calendar", "resource_shift"],
        P + "resource-planning/resources/resource-skills/utils/": ["resource", "skill"],
        P + "resource-planning/resources/resource-rates/utils/": ["resource"],
        P + "resource-planning/resources/resource-availability/utils/": ["resource"],
        P + "resource-planning/teams/utils/": ["employees", "department", "resource"],
        P + "resource-planning/skills/utils/": [],
        P + "resource-planning/capacity/utils/": ["resources", "departments", "team"],
        P + "resource-planning/recommendations/utils/": ["schedule_task"],
        P + "budget-planning/budgets/utils/": [],
        P + "budget-planning/versions/utils/": ["cost_center", "departments"],
        P + "budget-planning/lines/utils/": [
            "scope_item", "boq_budget_lines", "project_schedule", "cost_center", "budget_categories",
            "departments", "boq_budgeting_header", "accounts", "tax_codes", "uom", "currency",
            "boq_budgeting_versions", "schedule_task"],
        P + "budget-planning/categories/utils/": ["budget_categories", "accounts"],
        P + "budget-planning/cashflow/utils/": ["budgets", "versions"],
        P + "budget-planning/rolling-forecast/utils/": ["budgets"],
        P + "forecast/schedules/utils/": [],
        P + "forecast/delay-events/utils/": ["schedule_task"],
        P + "risk/register/utils/": [
            "portfolio", "risk_categories", "employee", "project_schedules", "program", "schedule_task"],
        P + "risk/responses/utils/": ["employee"],
        P + "risk/issues/utils/": ["employee"],
        P + "risk/assumptions/utils/": [],
        P + "risk/constraints/utils/": [],
        P + "risk/dependencies/utils/": [],
        P + "risk/lessons/utils/": ["risk_categories"],
        P + "stakeholders/register/utils/": ["employee", "portfolio", "program"],
        P + "stakeholders/meetings/utils/": ["portfolio", "program"],
        P + "stakeholders/meeting-action-items/utils/": ["employee"],
        P + "stakeholders/decisions/utils/": ["meetings"],
        P + "stakeholders/escalations/utils/": ["employee", "meeting", "portfolio", "program", "decision_logs"],
        P + "quality/defects/utils/": ["contents", "employees", "rca"],
        P + "quality/ncrs/utils/": ["contents", "quality_standard", "rca", "defects"],
        P + "ai/predictions/utils/": [],
    }

    def test_every_endpoint_serves_static(self):
        for path in self.ENDPOINTS:
            with self.subTest(path=path):
                r = self.get(path, static="true")
                self.assertEqual(r.status_code, 200, r.data)
                self.assertIn("companies", r.data)

    def test_every_list_flag_is_paginated(self):
        context = {"company_id": self.co, "project": "PM-PRJ-01", "project_code": "PM-PRJ-01", **PARENTS}
        for path, keys in self.ENDPOINTS.items():
            for key in keys:
                with self.subTest(path=path, key=key):
                    r = self.get(path, **{key: "true", **context})
                    self.assertEqual(r.status_code, 200, r.data)
                    self.assertEqual(set(r.data), {key})
                    self.assertTrue(_is_page(r.data[key]), r.data[key])
