"""
Accounting ``utils`` endpoints on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched with ``<key>_search``.
  * per-company figures (counts, chart type) come back whole under their own flag.
  * a list flag without ``company_id`` (or its parent id) -> 400.
"""
import uuid

from accounting.models import CompanyAccountingConfig, Currency
from project_management.models import Project, ProjectType
from tests.project_management.planning_and_forecasting.base import PlanningAPITestBase

A = "/api/accounting/"
U = A + "accounting-utils/"


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


class AccountingUtilsMetadataTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        CompanyAccountingConfig.objects.create(company=self.company_01, coa_type='SINGLE', sync_depth=2)
        for i in range(25):
            Currency.objects.create(company=self.company_01, code=f"C{i:02d}", name=f"Currency {i:02d}", symbol="$")
        project_type = ProjectType.objects.create(company=self.company_01, type_name="Building")
        Project.objects.create(project_code="ACC-PRJ-01", project_type=project_type, project_name="Tower One",
                               short_name="T1", project_location=self.location_01)

    def get(self, path, **params):
        return self.client.get(path, params)

    @property
    def co(self):
        return str(self.company_01.pk)

    # ── contract, in depth ────────────────────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get(U + "journal-entries/utils/", static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"journal_entry_statuses", "journal_entry_status_options", "companies"})
        self.assertEqual(r.data["journal_entry_statuses"][0], "All")

    def test_no_flags_returns_nothing(self):
        r = self.get(U + "journal-entries/utils/", company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data, {})

    def test_currencies_are_paged_and_searched(self):
        path = U + "journal/utils/"
        r = self.get(path, company_currency="true", company_id=self.co)
        self.assertEqual(set(r.data), {"company_currency"})
        self.assertEqual(r.data["company_currency"]["count"], 25)
        self.assertEqual(len(r.data["company_currency"]["results"]), 20)
        self.assertIn("company_currency_page=2", r.data["company_currency"]["next"])
        r = self.get(path, company_currency="true", company_id=self.co, company_currency_page=2)
        self.assertEqual(len(r.data["company_currency"]["results"]), 5)
        r = self.get(path, company_currency="true", company_id=self.co, company_currency_search="Currency 07")
        self.assertEqual([c["code"] for c in r.data["company_currency"]["results"]], ["C07"])

    def test_list_flag_without_company_is_a_400(self):
        for path, flag in [(U + "journal/utils/", "company_currency"), (A + "bank/utils/", "banks"),
                           (A + "eft/utils/", "bank_accounts"), (A + "cheque/utils/", "accounts")]:
            with self.subTest(path=path):
                r = self.get(path, **{flag: "true"})
                self.assertEqual(r.status_code, 400, r.data)

    def test_company_figures_come_back_whole(self):
        r = self.get(U + "accounting-configuration/utils/", statistics="true", company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["statistics"]["currency_count"], 25)
        r = self.get(U + "account/utils/", accouting_configuration_info="true", company_id=self.co)
        self.assertEqual(r.data["accouting_configuration_info"]["coa_type"], "SINGLE")
        r = self.get(U + "journal-entries/utils/", accounting_condigurations="true", company_id=self.co)
        self.assertIn("coa_type", r.data["accounting_condigurations"])

    def test_figures_for_another_users_company_are_refused(self):
        other = str(uuid.uuid4())
        r = self.get(U + "accounting-configuration/utils/", statistics="true", company_id=other)
        self.assertEqual(r.status_code, 403, r.data)

    def test_payroll_accounts_without_config_return_the_placeholder_page(self):
        r = self.get(A + "payroll-accounting-config/utils/", accounts="true", company_id=str(self.company_02.pk))
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["accounts"]["results"][0]["id"], "-1")

    def test_coa_entity_instances_need_their_type(self):
        path = U + "coa-entity/utils/"
        self.assertEqual(self.get(path, coa_entity_instances="true").status_code, 400)
        r = self.get(path, coa_entity_instances="true", coa_entity_type="Project")
        self.assertEqual(r.data["coa_entity_instances"]["results"],
                         [{"coa_entity_id": "ACC-PRJ-01", "coa_entity_name": "Tower One"}])

    def test_cheque_lists_need_their_parent(self):
        path = A + "cheque/utils/"
        self.assertEqual(self.get(path, cheque_books="true", company_id=self.co).status_code, 400)
        r = self.get(path, cheque_books="true", company_id=self.co, bank_account_pk=str(uuid.uuid4()))
        self.assertTrue(_is_page(r.data["cheque_books"]))
        r = self.get(path, cheque_leafs="true", company_id=self.co, cheque_book_id=str(uuid.uuid4()))
        self.assertTrue(_is_page(r.data["cheque_leafs"]))

    def test_tax_code_static_serves_every_tax_type(self):
        from accounting.tax_management.models import TaxType
        r = self.get(U + "accounting-configuration/tax-code/utils/", static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"tax_types", "companies"})
        self.assertEqual(r.data["tax_types"], dict(TaxType.choices))

    def test_tax_code_gl_accounts_are_searched_and_scoped(self):
        from accounting.models import Account
        for code, name, atype, nb in [("1100", "Input VAT Receivable", "ASSET", "DEBIT"),
                                      ("2100", "AIT Payable", "LIABILITY", "CREDIT")]:
            Account.objects.create(company=self.company_01, code=code, name=name, account_type=atype,
                                   normal_balance=nb, created_by_user_type='SYSTEM',
                                   updated_by_user_type='SYSTEM')
        path = U + "accounting-configuration/tax-code/utils/"
        r = self.get(path, gl_accounts="true", company_id=self.co, gl_accounts_search="VAT")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([a["code"] for a in r.data["gl_accounts"]["results"]], ["1100"])
        self.assertEqual(self.get(path, gl_accounts="true").status_code, 400)
        r = self.get(path, gl_accounts="true", company_id=str(uuid.uuid4()))
        self.assertEqual(r.status_code, 403, r.data)

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        U + "account/utils/": [],
        U + "accounting-configuration/utils/": ["fiscal_years"],
        U + "accounting-configuration/cost-center/utils/": ["employees", "projects", "locations"],
        U + "accounting-configuration/tax-code/utils/": ["gl_accounts"],
        U + "coa-entity/utils/": [],
        U + "journal-entries/utils/": ["company_journals", "company_fiscal_period", "company_currency"],
        U + "journal-lines/utils/": ["accounts", "cost_centers"],
        U + "journal/utils/": ["company_currency"],
        A + "bank/utils/": ["banks"],
        A + "bank-branch/utils/": ["banks"],
        A + "bank-account/utils/": ["banks"],
        A + "reconciliation/utils/": ["bank_accounts"],
        A + "eft/utils/": ["bank_accounts"],
        A + "cash-management/utils/": ["bank_accounts"],
        A + "cheque-book/utils/": ["bank_accounts"],
        A + "cheque/utils/": ["deposit_slips", "bank_accounts", "accounts", "journals", "cost_center",
                              "project", "subsidiary"],
        A + "deposit-slip/utils/": ["cheques"],
        A + "cheque-print-template/utils/": ["banks"],
        A + "payroll-accounting-config/utils/": ["accounts", "journal", "bank_accounts", "cost_centers",
                                                 "locations"],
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
