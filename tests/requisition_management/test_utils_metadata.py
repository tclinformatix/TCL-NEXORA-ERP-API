"""
Requisition ``utils`` endpoints on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched with ``<key>_search``.
  * a list flag without ``company_id`` (or its parent id) -> 400.
"""
from inventory_management.models import UnitOfMeasure
from project_management.models import Project, ProjectType
from snapshot.models import EmployeeModelSnapshot
from tests.project_management.planning_and_forecasting.base import PlanningAPITestBase

R = "/api/requisition-management/requisition-management-utils/"
INFO = R + "informations/utils/"


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


class RequisitionUtilsMetadataTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name="Building")
        self.project = Project.objects.create(project_code="REQ-PRJ-01", project_type=self.project_type,
                                              project_name="Tower One", short_name="T1",
                                              project_location=self.location_01)
        EmployeeModelSnapshot.objects.create(employee_id="EMP-IN", employee_full_name="Here Person",
                                             employee_status="Active", company_reference_id="1",
                                             working_location_id="1")
        EmployeeModelSnapshot.objects.create(employee_id="EMP-OUT", employee_full_name="Elsewhere Person",
                                             employee_status="Active", company_reference_id="1",
                                             working_location_id="OTHER")
        for i in range(25):
            UnitOfMeasure.objects.create(company=self.company_01, name=f"Unit {i:02d}", symbol=f"u{i:02d}")

    def get(self, path, **params):
        return self.client.get(path, params)

    @property
    def co(self):
        return str(self.company_01.pk)

    # ── contract, in depth ────────────────────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get(INFO, static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"requisition_status", "requisition_priority", "companies"})

    def test_no_flags_returns_nothing(self):
        r = self.get(INFO, company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data, {})

    def test_units_are_paged_and_searched(self):
        r = self.get(INFO, unit="true", company_id=self.co)
        self.assertEqual(set(r.data), {"unit"})
        self.assertEqual(r.data["unit"]["count"], 25)
        self.assertEqual(len(r.data["unit"]["results"]), 20)
        self.assertIn("unit_page=2", r.data["unit"]["next"])
        self.assertEqual(set(r.data["unit"]["results"][0]), {"id", "name", "symbol"})
        r = self.get(INFO, unit="true", company_id=self.co, unit_page=2)
        self.assertEqual(len(r.data["unit"]["results"]), 5)
        self.assertIsNone(r.data["unit"]["next"])
        r = self.get(INFO, unit="true", company_id=self.co, unit_search="Unit 07")
        self.assertEqual([u["name"] for u in r.data["unit"]["results"]], ["Unit 07"])

    def test_projects_keep_their_shape(self):
        r = self.get(INFO, projects="true", company_id=self.co)
        self.assertEqual(r.data["projects"]["results"],
                         [{"project_id": self.project.pk, "project_code": "REQ-PRJ-01", "project_name": "Tower One"}])

    def test_employees_are_scoped_to_the_users_locations(self):
        r = self.get(INFO, employees="true", company_id=self.co)
        self.assertEqual([e["employee_id"] for e in r.data["employees"]["results"]], ["EMP-IN"])

    def test_list_flag_without_company_is_a_400(self):
        r = self.get(INFO, unit="true")
        self.assertEqual(r.status_code, 400, r.data)

    def test_project_lists_need_the_project(self):
        r = self.get(INFO, cost_center="true", company_id=self.co)
        self.assertEqual(r.status_code, 400, r.data)
        r = self.get(INFO, project_works="true", company_id=self.co, project_code="REQ-PRJ-01")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(_is_page(r.data["project_works"]))

    def test_requisition_lines_need_their_requisition(self):
        r = self.get(INFO, requisition_lines="true", company_id=self.co)
        self.assertNotIn("requisition_lines", r.data)

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        INFO: ["unit", "projects", "employees", "company_warehouse", "warehouse"],
        R + "lines/informations/utils/": [],
        R + "summary-lines/informations/utils/": ["projects"],
        R + "summary-header/informations/utils/": ["dates", "project"],
    }

    def test_every_endpoint_serves_static(self):
        for path in self.ENDPOINTS:
            with self.subTest(path=path):
                r = self.get(path, static="true")
                self.assertEqual(r.status_code, 200, r.data)
                self.assertIn("companies", r.data)

    def test_every_list_flag_is_paginated(self):
        for path, keys in self.ENDPOINTS.items():
            for key in keys:
                with self.subTest(path=path, key=key):
                    r = self.get(path, **{key: "true", "company_id": self.co})
                    self.assertEqual(r.status_code, 200, r.data)
                    self.assertEqual(set(r.data), {key})
                    self.assertTrue(_is_page(r.data[key]), r.data[key])

    def test_summary_requisitions_are_per_project(self):
        path = R + "summary-lines/informations/utils/"
        self.assertEqual(self.get(path, requisitions="true", company_id=self.co).status_code, 400)
        r = self.get(path, requisitions="true", company_id=self.co, project_code="REQ-PRJ-01")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(_is_page(r.data["requisitions"]))
