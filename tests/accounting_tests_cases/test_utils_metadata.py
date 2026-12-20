"""
Accounting ``utils`` endpoints on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched with ``<key>_search``.
  * per-company figures (counts, chart type) come back whole under their own flag.
  * a list flag without ``company_id`` (or its parent id) -> 400.
"""
import re
import uuid
from unittest.mock import patch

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

    def test_static_choices_of_the_configuration_screens(self):
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.subsidiary_ledger_management.models import AccountSubLedgerPolicy, SubsidiaryEntityType
        C = U + "accounting-configuration/"
        policy = self.get(C + "subledger-policy/utils/", static="true").data
        self.assertEqual(set(policy["strictness"]), {"OPTIONAL", "REQUIRED"})
        flags = {f.name for f in AccountSubLedgerPolicy._meta.fields if f.name.startswith("allow_")}
        self.assertEqual(set(policy["entity_types"]), flags)
        entity = self.get(C + "subsidiary-entity/utils/", static="true").data
        self.assertEqual(entity["entity_types"], dict(SubsidiaryEntityType.choices))
        gl_fields = self.get(C + "gl-config/utils/", static="true").data["gl_fields"]
        self.assertIn("asset_account", [f["name"] for f in gl_fields])
        for field in gl_fields:
            self.assertEqual(field["required"], not AssetCategoryGLConfig._meta.get_field(field["name"]).blank)
        config = self.get(C + "utils/", static="true").data
        self.assertEqual(config["code_formats"], dict(CompanyAccountingConfig.CODE_FORMAT_CHOICES))
        self.assertEqual(config["spacing_strategies"], dict(CompanyAccountingConfig.SPACING_STRATEGY_CHOICES))
        period = self.get(A + "fiscal-period/utils/", static="true").data
        self.assertEqual(set(period["period_statuses"]), {"OPEN", "CLOSED", "LOCKED"})
        receipt = self.get(A + "receipt/utils/", static="true").data
        self.assertEqual(set(receipt), {"receipt_statuses", "receipt_types", "receipt_methods", "companies"})

    def test_account_pickers_offer_only_accounts_an_entry_may_use(self):
        from accounting.models import Account
        for code, name, atype, extra in [("1000", "Assets", "ASSET", {"is_header": True}),
                                         ("1100", "Cash at Bank", "ASSET", {}),
                                         ("1200", "Old Bank", "ASSET", {"is_active": False}),
                                         ("2100", "AIT Payable", "LIABILITY", {})]:
            Account.objects.create(company=self.company_01, code=code, name=name, account_type=atype,
                                   normal_balance="DEBIT" if atype == "ASSET" else "CREDIT",
                                   created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM', **extra)
        C = U + "accounting-configuration/"
        for path, key, codes in [(C + "tax-code/utils/", "gl_accounts", ["1100", "2100"]),
                                 (C + "subledger-policy/utils/", "gl_accounts", ["1100", "2100"]),
                                 (C + "gl-config/utils/", "gl_accounts", ["1100", "2100"]),
                                 (C + "treasury-config/utils/", "gl_accounts", ["1100", "2100"]),
                                 (A + "receipt/utils/", "accounts", ["1100", "2100"]),
                                 # A bank account may only be tagged with an ASSET account.
                                 (A + "bank-account/utils/", "gl_accounts", ["1100"])]:
            with self.subTest(path=path):
                r = self.get(path, **{key: "true", "company_id": self.co})
                self.assertEqual([a["code"] for a in r.data[key]["results"]], codes)
        # A new bank ledger account is created under a header.
        r = self.get(A + "bank-account/utils/", gl_accounts="true", include_headers="true", company_id=self.co)
        self.assertEqual([a["code"] for a in r.data["gl_accounts"]["results"]], ["1000", "1100"])

    def test_multi_entity_chart_lists_every_account_unless_an_entity_is_given(self):
        from accounting.models import Account
        CompanyAccountingConfig.objects.filter(company=self.company_01).update(coa_type="MULTIPLE")
        # bulk_create: save() assigns the entity's code prefix, beside the point here.
        Account.objects.bulk_create([
            Account(company=self.company_01, code=code, name=code, account_type="ASSET", normal_balance="DEBIT",
                    coa_entity_id=entity, created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')
            for code, entity in [("1100", ""), ("1200", "P1"), ("1300", "P2")]])
        path = U + "journal-lines/utils/"
        codes = lambda r: [a["code"] for a in r.data["accounts"]["results"]]
        self.assertEqual(codes(self.get(path, accounts="true", company_id=self.co)), ["1100", "1200", "1300"])
        self.assertEqual(codes(self.get(path, accounts="true", company_id=self.co, coa_entity_id="P1")), ["1200"])

    def test_treasury_cost_centers_are_active_and_searched(self):
        from cost_center.models import CostCenter
        for name, active in [("Head Office", True), ("Site", True), ("Head Closed", False)]:
            CostCenter.objects.create(company=self.company_01, cost_center_name=name, is_active=active)
        r = self.get(U + "accounting-configuration/treasury-config/utils/", cost_centers="true",
                     company_id=self.co, cost_centers_search="head")
        rows = r.data["cost_centers"]["results"]
        self.assertEqual([c["cost_center_name"] for c in rows], ["Head Office"])
        self.assertEqual(set(rows[0]), {"id", "cost_center_name", "short_name"})

    def test_static_companies_are_the_short_form(self):
        for path in (U + "journal-lines/utils/", U + "accounting-configuration/utils/"):
            with self.subTest(path=path):
                r = self.get(path, static="true")
                self.assertEqual(set(r.data["companies"][0]), {"id", "reference_id", "company_name"})
        # The config modal maps over this one, so it stays a list.
        self.assertIsInstance(r.data["entity_types"], list)

    def test_branches_narrow_to_their_bank(self):
        from accounting.bank_management.models import Bank, BankBranch
        banks = [Bank.objects.create(company=self.company_01, name=n, short_name=n, created_by=self.employee_01)
                 for n in ("AAA", "BBB")]
        for bank in banks:
            BankBranch.objects.create(bank=bank, branch_name=f"{bank.name} Main", branch_code="01")
        path = A + "bank-account/utils/"
        r = self.get(path, branches="true", company_id=self.co)
        self.assertEqual(r.data["branches"]["count"], 2)
        r = self.get(path, branches="true", company_id=self.co, bank_id=str(banks[0].pk))
        self.assertEqual([b["branch_name"] for b in r.data["branches"]["results"]], ["AAA Main"])
        self.assertEqual(self.get(path, branches="true", company_id=self.co, bank_id="x").status_code, 400)

    def test_payments_and_cheques_offer_only_usable_rows(self):
        import datetime
        from accounting.models import Account, Journal
        from cost_center.models import CostCenter
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.cheque_management.models import Cheque
        from accounting.payment_management.models import Payment, PaymentStatus
        today = datetime.date(2026, 1, 1)
        bank = Bank.objects.create(company=self.company_01, name="AAA", short_name="AAA", created_by=self.employee_01)
        account = BankAccount(bank=bank, company=self.company_01, branch_name="Main", account_number="1",
                              address="x", city="x", zip_code="1", created_by=self.employee_01)
        BankAccount.objects.bulk_create([account])
        currency = Currency.objects.filter(company=self.company_01).first()
        Payment.objects.bulk_create([
            Payment(company=self.company_01, payment_no=status, status=status, amount=1, bank_account=account,
                    currency=currency, payment_date=today) for status in PaymentStatus.values])
        r = self.get(A + "eft/utils/", payments="true", company_id=self.co)
        self.assertEqual({p["status"] for p in r.data["payments"]["results"]}, {"APPROVED", "RELEASED", "POSTED"})

        ledger = Account.objects.create(company=self.company_01, code="1100", name="Cash at Bank", account_type="ASSET",
                                        normal_balance="DEBIT", created_by_user_type='SYSTEM',
                                        updated_by_user_type='SYSTEM')
        journal = Journal.objects.create(company=self.company_01, code="CHQ", name="Cheques",
                                         default_currency=currency)
        center = CostCenter.objects.create(company=self.company_01, cost_center_name="HQ")
        Cheque.objects.bulk_create([
            Cheque(company=self.company_01, cheque_number=f"{direction}-{status}", direction=direction, status=status,
                   amount=1, cheque_date=today, received_or_issued_date=today, clearing_date=today,
                   bank_account=account, account=ledger, journal_type=journal, cost_center=center,
                   project=Project.objects.get(project_code="ACC-PRJ-01"))
            for direction, status in [("RECEIVED", "RECEIVED"), ("RECEIVED", "BOUNCED"), ("RECEIVED", "CANCELLED"),
                                      ("ISSUED", "ISSUED")]])
        r = self.get(A + "receipt/utils/", cheques="true", company_id=self.co)
        self.assertEqual([c["cheque_number"] for c in r.data["cheques"]["results"]], ["RECEIVED-RECEIVED"])

    def test_cheque_books_and_leaves_stay_in_the_company_asked_for(self):
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.cheque_management.models import ChequeBook, ChequeLeaf
        bank = Bank.objects.create(company=self.company_01, name="AAA", short_name="AAA", created_by=self.employee_01)
        account = BankAccount(bank=bank, company=self.company_01, branch_name="Main", account_number="1",
                              address="x", city="x", zip_code="1", created_by=self.employee_01)
        BankAccount.objects.bulk_create([account])
        book, = ChequeBook.objects.bulk_create([ChequeBook(bank_account=account, cheque_book_no="B1",
                                                           cheque_book_name="B1", first_page_number=1,
                                                           last_page_number=1, total_pages=1)])
        ChequeLeaf.objects.bulk_create([ChequeLeaf(cheque_book=book, cheque_page_number=1, numeric_number=1)])
        for key, parent in [("cheque_books", {"bank_account_pk": str(account.pk)}),
                            ("cheque_leafs", {"cheque_book_id": str(book.pk)})]:
            for company, count in [(self.company_01, 1), (self.company_02, 0)]:
                with self.subTest(key=key, company=company.company_name):
                    r = self.get(A + "cheque/utils/", **{key: "true", "company_id": str(company.pk)}, **parent)
                    self.assertEqual(r.status_code, 200, r.data)
                    self.assertEqual(r.data[key]["count"], count)

    # Lists added with a company check: no company is a 400, someone else's a 403.
    SCOPED = {
        U + "accounting-configuration/utils/": ["currencies"],
        U + "accounting-configuration/cost-center/utils/": ["employees", "projects", "locations", "cost_center_types"],
        U + "accounting-configuration/subledger-policy/utils/": ["gl_accounts"],
        U + "accounting-configuration/gl-config/utils/": ["gl_accounts"],
        U + "accounting-configuration/treasury-config/utils/": ["gl_accounts", "journals", "cost_centers"],
        A + "fx-rate/utils/": ["currencies"],
        A + "fiscal-period/utils/": ["fiscal_years"],
        A + "receipt/utils/": ["bank_accounts", "accounts", "cost_centers", "subsidiary_entities", "cheques"],
        A + "bank-account/utils/": ["banks", "gl_accounts", "currencies", "branches"],
        A + "eft/utils/": ["bank_accounts", "payments"],
        U + "journal-lines/utils/": ["accounts", "cost_centers", "subsidiary_entities"],
        A + "cheque/utils/": ["deposit_slips", "bank_accounts", "cheque_books", "accounts", "journals", "cost_center",
                              "project", "subsidiary", "cheque_leafs"],
        A + "cheque-book/utils/": ["bank_accounts"],
        A + "reconciliation/utils/": ["bank_accounts"],
        A + "cash-management/utils/": ["bank_accounts"],
        A + "deposit-slip/utils/": ["cheques"],
        A + "cheque-print-template/utils/": ["banks"],
        A + "payroll-accounting-config/utils/": ["accounts", "journal", "bank_accounts", "cost_centers", "locations"],
        A + "payment/utils/": ["bank_accounts", "suppliers", "accounts", "cost_centers", "cheques", "cheque_books",
                               "purchase_orders", "employees", "employee_purchase_orders", "projects",
                               "employee_balance"],
        A + "movement/utils/": ["accounts", "account"],
    }

    def test_new_lists_need_a_company_the_user_may_see(self):
        for path, keys in self.SCOPED.items():
            for key in keys:
                with self.subTest(path=path, key=key):
                    self.assertEqual(self.get(path, **{key: "true"}).status_code, 400)
                    r = self.get(path, **{key: "true", "company_id": str(uuid.uuid4())})
                    self.assertEqual(r.status_code, 403, r.data)

    def test_record_lists_need_a_company_the_user_may_see(self):
        for name in ("cheque", "cheque-book", "deposit-slip", "cheque-print-template", "eft", "reconciliation",
                     "bank-account", "bank-branch"):
            with self.subTest(name=name):
                path = f"{A}{name}/fetch/"
                self.assertEqual(self.get(path).status_code, 400)
                self.assertEqual(self.get(path, company_id=str(uuid.uuid4())).status_code, 403)
                self.assertEqual(self.get(path, company_id=self.co).status_code, 200)

    def test_registers_need_a_company_the_user_may_see(self):
        for path in (A + "reconciliation/fetch-statements/", A + "cheque/pdc-register/"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status_code, 400)
                self.assertEqual(self.get(path, company_id=str(uuid.uuid4())).status_code, 403)
                self.assertEqual(self.get(path, company_id=self.co).status_code, 200)

    def test_group_position_stays_in_the_users_companies(self):
        path = A + "cash-management/group-position/"
        listed = lambda r: {c["company"] for c in r.data["companies"]}
        other = str(self.company_02.pk)
        self.assertEqual(listed(self.get(path)), {self.co, other})
        self.assertEqual(listed(self.get(path, companies=f"{self.co},{other}")), {self.co, other})
        self.mock_company.return_value = (self.company_01, [self.company_01])
        self.assertEqual(listed(self.get(path)), {self.co})
        self.assertEqual(listed(self.get(path, company_id=self.co)), {self.co})
        for params in ({"companies": f"{self.co},{other}"}, {"company_id": other}, {"companies": "x"}):
            with self.subTest(params=params):
                self.assertEqual(self.get(path, **params).status_code, 403)

    def test_movement_accounts_are_the_active_ones_with_children(self):
        from accounting.models import Account

        def add(code, parent=None, company=self.company_01, **extra):
            return Account.objects.create(company=company, code=code, name=f"Account {code}", account_type="ASSET",
                                          normal_balance="DEBIT", parent=parent, created_by_user_type='SYSTEM',
                                          updated_by_user_type='SYSTEM', **extra)
        root = add("1000", is_header=True)
        add("1110", parent=add("1100", parent=root, is_header=True))
        add("2000")
        add("9100", company=self.company_02, parent=add("9000", company=self.company_02, is_header=True))
        path = A + "movement/utils/"
        r = self.get(path, accounts="true", company_id=self.co)
        self.assertEqual([a["code"] for a in r.data["accounts"]["results"]], ["1000", "1100"])
        old = {a["code"]: a for a in self.get(A + "movement/fetch-accounts/").data["data"]}
        self.assertEqual(set(old), {"1000", "1100", "9000"})
        self.assertEqual([dict(a) for a in r.data["accounts"]["results"]], [dict(old["1000"]), dict(old["1100"])])
        r = self.get(path, accounts="true", company_id=self.co, accounts_search="1100")
        self.assertEqual(r.data["accounts"]["count"], 1)

    def test_movement_reads_stay_in_the_company_asked_for(self):
        import datetime
        from accounting.models import Account, FiscalPeriod, FiscalYear, Journal, JournalEntry
        day = datetime.date(2026, 1, 1)
        stamp = {"created_by_user_type": "SYSTEM", "updated_by_user_type": "SYSTEM"}
        records = {}
        for company in (self.company_01, self.company_02):
            parent, leaf = [Account.objects.create(company=company, code=code, name=code, account_type="ASSET",
                                                   normal_balance="DEBIT", is_header=header, **stamp)
                            for code, header in (("1000", True), ("1100", False))]
            Account.objects.filter(pk=leaf.pk).update(parent=parent)
            currency = Currency.objects.create(company=company, code="BDT", name="Taka", symbol="T")
            journal = Journal.objects.create(company=company, code=f"GEN{company.reference_id}", name="General",
                                             default_currency=currency)
            year, = FiscalYear.objects.bulk_create([
                FiscalYear(company=company, start_date=day, end_date=datetime.date(2026, 12, 31))])
            period, = FiscalPeriod.objects.bulk_create([
                FiscalPeriod(fiscal_year=year, name="Jan", start_date=day, end_date=datetime.date(2026, 1, 31))])
            entry, = JournalEntry.objects.bulk_create([JournalEntry(
                company=company, journal=journal, period=period, currency=currency, date=day,
                doc_no=f"JV-{company.reference_id}")])
            records[company] = {"": ("account_id", parent.pk), "-journal-lines": ("account_id", leaf.pk),
                                "-journal-entry": ("journal_entry_id", entry.pk)}
        other = str(self.company_02.pk)
        self.mock_company.return_value = (self.company_01, [self.company_01])
        for suffix, (param, own) in records[self.company_01].items():
            path = f"{A}movement/fetch-accounting-movement{suffix}/"
            foreign = records[self.company_02][suffix][1]
            for company_id, pk, status in [(self.co, own, 200), (other, foreign, 403), (other, own, 403),
                                           (self.co, foreign, 400)]:
                with self.subTest(path=path, status=status):
                    r = self.get(path, company_id=company_id, start_date="2026-01-01", **{param: str(pk)})
                    self.assertEqual(r.status_code, status, r.data)

        # The PDF exports of the same three reads, which also need the export permission.
        # The frontend sends the company's id as ``company_reference_id``.
        for suffix, export in self.MOVEMENT_EXPORTS.items():
            param, own = records[self.company_01][suffix]
            foreign = records[self.company_02][suffix][1]
            # The account export hands a leaf over to the journal-lines one.
            # Links written into the reports name the company by its short reference instead.
            for company_id, pk, status in [(self.co, own, 200), (other, foreign, 403), (other, own, 403),
                                           (self.co, foreign, 400), (self.company_01.reference_id, own, 200),
                                           (self.company_01.reference_id, foreign, 400),
                                           (self.company_02.reference_id, foreign, 403)]:
                with self.subTest(export=export, status=status), patch(
                        "accounting.reports.utils.AccountingReportUtils._get_company_logo", return_value=""):
                    r = self.get(A + export, company_reference_id=company_id, start_date="2026-01-01",
                                 **{param: str(pk)})
                    self.assertEqual(r.status_code, status)
                    if status == 200:
                        self.assertEqual(r["Content-Type"], "application/pdf")

        # A link handed out with a movement opens as it is.
        param, own = records[self.company_01][""]
        r = self.get(A + "movement/fetch-accounting-movement/", company_id=self.co, start_date="2026-01-01",
                     **{param: str(own)})
        links = re.findall(r"http://testserver(/api/accounting/report/movement/[^'\"]+)", str(r.data))
        self.assertTrue(links)
        for link in links:
            with self.subTest(link=link), patch(
                    "accounting.reports.utils.AccountingReportUtils._get_company_logo", return_value=""):
                self.assertIn("company_reference_id=1&", link)
                self.assertEqual(self.client.get(link).status_code, 200)

    MOVEMENT_EXPORTS = {
        "": "report/movement/export-accounting-movement/",
        "-journal-lines": "report/movement/journal-lines/export-accounting-movement-journal_lines/",
        "-journal-entry": "report/movement/journal-entry/export-accounting-movement-journal_entry/",
    }

    def test_report_logo_is_asked_for_by_the_short_reference(self):
        from types import SimpleNamespace
        from accounting.reports.utils import AccountingReportUtils
        for sent in (self.co, self.company_01.reference_id):
            with self.subTest(sent=sent), patch("accounting.reports.utils.HRMServiceClient") as hrm:
                hrm.return_value.get.return_value = None
                request = SimpleNamespace(query_params={"company_reference_id": sent})
                self.assertEqual(AccountingReportUtils(request)._get_company_logo(), "")
                hrm.return_value.get.assert_called_once_with(
                    "sync_provider/companies/image/?company_reference_id=1")

    def test_movement_exports_need_the_export_permission(self):
        self.mock_permission.side_effect = lambda *args, **kw: kw.get("action") != "export"
        for export in self.MOVEMENT_EXPORTS.values():
            with self.subTest(export=export):
                r = self.get(A + export, company_reference_id=self.co, start_date="2026-01-01")
                self.assertEqual(r.status_code, 403)
                self.assertIn("accounting-reports.export", r.json()["error"])

    def test_payment_static_choices(self):
        from accounting.payment_management.models import PaymentMethod, PaymentStatus, PaymentType
        r = self.get(A + "payment/utils/", static="true")
        self.assertEqual(set(r.data), {"payment_types", "payment_methods", "payment_statuses", "companies"})
        self.assertEqual(r.data["payment_types"], dict(PaymentType.choices))
        self.assertEqual(r.data["payment_methods"], dict(PaymentMethod.choices))
        self.assertEqual(r.data["payment_statuses"], dict(PaymentStatus.choices))

    def test_payment_lists_serve_the_rows_of_their_lookup(self):
        import datetime
        from accounting.bank_management.models import Bank, BankAccount
        from accounting.cheque_management.models import Cheque, ChequeBook, ChequeLeaf
        from accounting.models import Account, Journal
        from cost_center.models import CostCenter
        from procurement.purchase_order.models import PurchaseOrder
        from supplier_management.models import Vendor
        today = datetime.date(2026, 1, 1)
        stamp = {"created_by_user_type": "SYSTEM", "updated_by_user_type": "SYSTEM"}
        bank = Bank.objects.create(company=self.company_01, name="AAA", short_name="AAA", created_by=self.employee_01)
        banks = BankAccount.objects.bulk_create([
            BankAccount(bank=bank, company=self.company_01, branch_name="Main", account_number=n, status="ACTIVE",
                        address="x", city="x", zip_code="1", created_by=self.employee_01) for n in ("1", "2")])
        ledger = Account.objects.create(company=self.company_01, code="1100", name="Cash", account_type="ASSET",
                                        normal_balance="DEBIT", **stamp)
        Account.objects.create(company=self.company_01, code="1000", name="Assets", account_type="ASSET",
                               normal_balance="DEBIT", is_header=True, **stamp)
        center = CostCenter.objects.create(company=self.company_01, cost_center_name="HQ")
        journal = Journal.objects.create(company=self.company_01, code="CHQ", name="Cheques",
                                         default_currency=Currency.objects.filter(company=self.company_01).first())
        Cheque.objects.bulk_create([
            Cheque(company=self.company_01, cheque_number=f"{status}-{account.account_number}", direction="ISSUED",
                   status=status, amount=1, cheque_date=today, received_or_issued_date=today, clearing_date=today,
                   bank_account=account, account=ledger, journal_type=journal, cost_center=center,
                   project=Project.objects.get(project_code="ACC-PRJ-01"))
            for status in ("DRAFT", "ISSUED") for account in banks])
        # The second book has no leaf left.
        books = ChequeBook.objects.bulk_create([
            ChequeBook(bank_account=banks[0], cheque_book_no=n, cheque_book_name=n, first_page_number=1,
                       last_page_number=1, total_pages=1) for n in ("B1", "B2")])
        ChequeLeaf.objects.bulk_create([ChequeLeaf(cheque_book=books[0], cheque_page_number=1, numeric_number=1)])
        vendors = Vendor.objects.bulk_create([
            Vendor(company=self.company_01, supplier_name=n, vendor_code=n, is_active=active)
            for n, active in [("Steel Co", True), ("Closed Co", False)]])
        currency = Currency.objects.filter(company=self.company_01).first()
        order = {"company": self.company_01, "expected_delivery_date": today, "created_by": self.employee_01, "purchaser": self.employee_01,
                 "grand_total": 10, "exchange_currency": currency, "purchase_currency": currency}
        PurchaseOrder.objects.bulk_create([
            PurchaseOrder(po_no="PO-1", supplier=vendors[0], status="APPROVED", **order),
            PurchaseOrder(po_no="PO-2", supplier=vendors[0], status="DRAFT", **order),
            PurchaseOrder(po_no="PO-3", settlement_mode="EMPLOYEE", settlement_employee=self.employee_01,
                          status="APPROVED", **order)])
        other_type = ProjectType.objects.create(company=self.company_02, type_name="Road")
        Project.objects.create(project_code="OTHER-01", project_type=other_type, project_name="Elsewhere",
                               short_name="E", project_location=self.location_01)

        supplier = {"supplier": str(vendors[0].pk)}
        for key, extra, field, expected in [
                ("bank_accounts", {}, "account_number", ["1", "2"]),
                ("suppliers", {}, "label", ["Steel Co"]),
                ("accounts", {}, "code", ["1100"]),
                ("cost_centers", {}, "label", ["HQ"]),
                ("cheques", {"bank_account": str(banks[0].pk)}, "cheque_number", ["DRAFT-1"]),
                ("cheque_books", {}, "cheque_book_no", ["B1"]),
                ("purchase_orders", supplier, "po_no", ["PO-1"]),
                ("employees", {}, "id", ["EMP-001"]),
                ("employee_purchase_orders", {"employee": "EMP-001"}, "po_no", ["PO-3"]),
                ("projects", {}, "id", ["ACC-PRJ-01"])]:
            with self.subTest(key=key):
                r = self.get(A + "payment/utils/", **{key: "true", "company_id": self.co}, **extra)
                self.assertEqual(r.status_code, 200, r.data)
                rows = r.data[key]["results"]
                self.assertEqual([row[field] for row in rows], expected)
                old = self.get(f"{A}payment/lookups/{key.replace('_', '-')}/", company_id=self.co, **extra)
                self.assertEqual(old.data["results"], rows)
                r = self.get(A + "payment/utils/", **{key: "true", "company_id": self.co, f"{key}_search": "zzz"}, **extra)
                self.assertEqual(r.data[key]["count"], 0)

        path = A + "payment/utils/"
        # These two can't be answered without their parent.
        self.assertEqual(self.get(path, purchase_orders="true", company_id=self.co).status_code, 400)
        self.assertEqual(self.get(path, employee_balance="true", company_id=self.co).status_code, 400)
        self.assertEqual(self.get(path, cheques="true", company_id=self.co, bank_account="x").status_code, 400)
        r = self.get(path, employee_balance="true", company_id=self.co, employee="EMP-001")
        old = self.get(A + "payment/lookups/employee-balance/", company_id=self.co, employee="EMP-001")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["employee_balance"], old.data)

    def test_branches_of_a_bank_out_of_reach_are_not_listed(self):
        from accounting.bank_management.models import Bank, BankBranch
        bank = Bank.objects.create(company=self.company_01, name="AAA", short_name="AAA", created_by=self.employee_01)
        BankBranch.objects.create(bank=bank, branch_name="Main", branch_code="01")
        path = A + "bank-branch/fetch/"
        self.assertEqual(len(self.get(path, bank=str(bank.pk)).data["results"]), 1)
        self.mock_company.return_value = (self.company_02, [self.company_02])
        self.assertEqual(self.get(path, bank=str(bank.pk)).data["results"], [])

    def test_utils_refuse_a_user_without_the_permission(self):
        self.mock_permission.return_value = False
        self.mock_permissions_map.side_effect = lambda *a, **kw: {}
        for path in [*self.SCOPED, U + "coa-entity/utils/", A + "currencies/utils/", A + "fiscal-year/utils/",
                     U + "accounting-configuration/subsidiary-entity/utils/"]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path, static="true").status_code, 403)

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        U + "account/utils/": [],
        U + "accounting-configuration/utils/": ["fiscal_years", "currencies"],
        U + "accounting-configuration/subledger-policy/utils/": ["gl_accounts"],
        U + "accounting-configuration/subsidiary-entity/utils/": [],
        U + "accounting-configuration/gl-config/utils/": ["gl_accounts"],
        U + "accounting-configuration/treasury-config/utils/": ["gl_accounts", "journals", "cost_centers"],
        A + "currencies/utils/": [],
        A + "fx-rate/utils/": ["currencies"],
        A + "fiscal-year/utils/": [],
        A + "fiscal-period/utils/": ["fiscal_years"],
        A + "receipt/utils/": ["bank_accounts", "accounts", "cost_centers", "subsidiary_entities", "cheques"],
        U + "accounting-configuration/cost-center/utils/": ["employees", "projects", "locations", "cost_center_types"],
        U + "accounting-configuration/tax-code/utils/": ["gl_accounts"],
        U + "coa-entity/utils/": [],
        U + "journal-entries/utils/": ["company_journals", "company_fiscal_period", "company_currency"],
        U + "journal-lines/utils/": ["accounts", "cost_centers", "subsidiary_entities"],
        U + "journal/utils/": ["company_currency"],
        A + "bank/utils/": ["banks"],
        A + "bank-branch/utils/": ["banks"],
        A + "bank-account/utils/": ["banks", "gl_accounts", "currencies", "branches"],
        A + "reconciliation/utils/": ["bank_accounts"],
        A + "eft/utils/": ["bank_accounts", "payments"],
        A + "cash-management/utils/": ["bank_accounts"],
        A + "cheque-book/utils/": ["bank_accounts"],
        A + "cheque/utils/": ["deposit_slips", "bank_accounts", "accounts", "journals", "cost_center",
                              "project", "subsidiary"],
        A + "deposit-slip/utils/": ["cheques"],
        A + "cheque-print-template/utils/": ["banks"],
        A + "payroll-accounting-config/utils/": ["accounts", "journal", "bank_accounts", "cost_centers",
                                                 "locations"],
        A + "payment/utils/": ["bank_accounts", "suppliers", "accounts", "cost_centers", "cheques", "cheque_books",
                               "employees", "employee_purchase_orders", "projects"],
        A + "movement/utils/": ["accounts", "account"],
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
