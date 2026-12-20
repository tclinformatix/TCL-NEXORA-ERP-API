"""
seed_bank_treasury_demo
=======================
Idempotent demo data for the Bank & Treasury suite. Creates a company, employee,
currency, chart of accounts, journals, fiscal year/period, cost center,
TreasuryAccountingConfig + ProcurementAccountingConfig, a supplier (+ auto
SubsidiaryEntity), bank + branch + bank account, a cheque book with leaves, and a
BILLED purchase payable (PO + GRN) so a vendor payment is runnable end-to-end.

Prints a JSON block of all IDs — paste the values into the Apidog environment.

    python manage.py seed_bank_treasury_demo
"""

import json
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from accounting.models import (
    Currency, Account, Journal, FiscalYear, FiscalPeriod,
)
from cost_center.models import CostCenter, CostCenterType
from supplier_management.models import Supplier
from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

from accounting.bank_management.models import (
    Bank, BankBranch, BankAccount, TreasuryAccountingConfig, BankAccountStatus, BankStatus,
)
from accounting.cheque_management.utils.cheque_book_service import ChequeBookService

REF = "BTDEMO"


class Command(BaseCommand):
    help = "Seed idempotent demo data for the Bank & Treasury suite and print IDs."

    def add_arguments(self, parser):
        parser.add_argument('--company', help='reference_id of an existing company to seed, '
                                              'instead of creating the demo one.')

    @transaction.atomic
    def handle(self, *args, **options):
        today = date.today()

        if options.get('company'):
            company = CompanyModelSnapShot.objects.filter(reference_id=options['company']).first()
            if company is None:
                raise CommandError(f"No company with reference_id {options['company']!r}")
            employee = EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id).order_by('employee_id').first()
            if employee is None:
                raise CommandError(f"No employees for company {company.company_name!r}")
        else:
            company, _ = CompanyModelSnapShot.objects.get_or_create(
                reference_id=REF,
                defaults={"company_name": "Bank Treasury Demo Co", "company_short_name": "BTD"},
            )
            employee, _ = EmployeeModelSnapshot.objects.get_or_create(
                employee_id="BTDEMP01",
                defaults={"company_reference_id": REF, "employee_full_name": "Treasury Demo User",
                          "employee_status": "active"},
            )
        currency, _ = Currency.objects.get_or_create(
            company=company, code="BDT", defaults={"name": "Taka", "symbol": "৳", "precision": 2},
        )

        def acc(code, name, atype, nb):
            obj, _ = Account.objects.get_or_create(
                company=company, code=code,
                defaults={"name": name, "account_type": atype, "normal_balance": nb,
                          "created_by_user_type": "SYSTEM", "updated_by_user_type": "SYSTEM"},
            )
            return obj

        a = {
            "bank_cash": acc("1010", "Bank - Operating", "ASSET", "DEBIT"),
            "cash_in_transit": acc("1015", "Cash in Transit", "ASSET", "DEBIT"),
            "cheques_in_hand": acc("1020", "Cheques in Hand", "ASSET", "DEBIT"),
            "ar": acc("1100", "Accounts Receivable", "ASSET", "DEBIT"),
            "input_vat": acc("1300", "Input VAT", "ASSET", "DEBIT"),
            "clearing": acc("2050", "GR-IR Clearing", "LIABILITY", "CREDIT"),
            "ap": acc("2001", "Accounts Payable", "LIABILITY", "CREDIT"),
            "outstanding_cheques": acc("2055", "Outstanding Cheques", "LIABILITY", "CREDIT"),
            "ait_payable": acc("2100", "AIT Payable", "LIABILITY", "CREDIT"),
            "customer_advance": acc("2200", "Customer Advance", "LIABILITY", "CREDIT"),
            "security_deposit": acc("2210", "Security Deposit", "LIABILITY", "CREDIT"),
            "interest_income": acc("3001", "Interest Income", "INCOME", "CREDIT"),
            "bank_charge": acc("4001", "Bank Charges", "EXPENDITURE", "DEBIT"),
            "interest_expense": acc("4002", "Interest Expense", "EXPENDITURE", "DEBIT"),
            "bounce_fee": acc("4003", "Cheque Bounce Fees", "EXPENDITURE", "DEBIT"),
            # Phase 3-4 accounts
            "investment": acc("1200", "Investments", "ASSET", "DEBIT"),
            "lc_margin": acc("1400", "LC/BG Margin", "ASSET", "DEBIT"),
            "loan_liability": acc("2300", "Loan Payable", "LIABILITY", "CREDIT"),
            "commission_exp": acc("4200", "Commission Expense", "EXPENDITURE", "DEBIT"),
            "claim_exp": acc("4210", "Guarantee Claim Expense", "EXPENDITURE", "DEBIT"),
            "fx_ug": acc("3100", "FX Unrealized Gain", "INCOME", "CREDIT"),
            "fx_ul": acc("4100", "FX Unrealized Loss", "EXPENDITURE", "DEBIT"),
            "fx_rg": acc("3110", "FX Realized Gain", "INCOME", "CREDIT"),
            "fx_rl": acc("4110", "FX Realized Loss", "EXPENDITURE", "DEBIT"),
        }

        def journal(name, category):
            obj, _ = Journal.objects.get_or_create(
                company=company, name=name, defaults={"category": category, "default_currency": currency},
            )
            return obj

        bank_journal = journal("Bank Journal", "BANK")
        payment_journal = journal("Payment Journal", "BANK")
        receipt_journal = journal("Receipt Journal", "BANK")
        cheque_journal = journal("Cheque Journal", "BANK")
        purchase_journal = journal("Purchase Journal", "PURCHASE")

        fy, _ = FiscalYear.objects.get_or_create(
            company=company, start_date=date(today.year, 1, 1),
            defaults={"end_date": date(today.year, 12, 31), "is_active": True, "is_closed": False},
        )
        period, _ = FiscalPeriod.objects.get_or_create(
            fiscal_year=fy, name=f"FY{today.year}",
            defaults={"start_date": date(today.year, 1, 1), "end_date": date(today.year, 12, 31),
                      "status": "OPEN"},
        )

        cc_type, _ = CostCenterType.objects.get_or_create(company=company, type_name="General")
        cost_center, _ = CostCenter.objects.get_or_create(
            cost_center_type=cc_type, cost_center_name="Head Office",
            defaults={"short_name": "HO"},
        )

        from project_management.models import Project
        project, _ = Project.objects.get_or_create(
            project_code="BTD-PRJ-01", defaults={"project_name": "Treasury Demo Project", "short_name": "BTDP"})

        treasury_cfg, _ = TreasuryAccountingConfig.objects.get_or_create(
            company=company,
            defaults={
                "bank_journal": bank_journal, "payment_journal": payment_journal,
                "receipt_journal": receipt_journal,
                "bank_charge_expense": a["bank_charge"], "interest_income": a["interest_income"],
                "interest_expense": a["interest_expense"], "cash_in_transit": a["cash_in_transit"],
                "default_ar_control": a["ar"], "default_ap_control": a["ap"],
                "customer_advance_account": a["customer_advance"],
                "security_deposit_account": a["security_deposit"],
                "cheques_in_hand_account": a["cheques_in_hand"],
                # outstanding_cheques_clearing deliberately unset — outgoing cheques use the
                # direct method (Bank credited at issue); the account is DEPRECATED.
                "cheque_bounce_fee_expense": a["bounce_fee"],
                "fx_unrealized_gain": a["fx_ug"], "fx_unrealized_loss": a["fx_ul"],
                "fx_realized_gain": a["fx_rg"], "fx_realized_loss": a["fx_rl"],
                "default_cost_center": cost_center,
            },
        )

        from procurement.purchase_payable.models import ProcurementAccountingConfig
        proc_cfg, _ = ProcurementAccountingConfig.objects.get_or_create(
            company=company,
            defaults={"default_ap_account": a["clearing"], "default_grn_journal": purchase_journal,
                      "vendor_bill_journal": purchase_journal, "grni_ap_account": a["ap"],
                      "input_vat_account": a["input_vat"], "ait_payable_account": a["ait_payable"]},
        )

        supplier, _ = Supplier.objects.get_or_create(
            company=company, supplier_name="Demo Supplier Ltd",
            defaults={"office_address": "Dhaka", "bank_name": "Demo Bank", "branch_name": "Gulshan",
                      "account_name": "Demo Supplier", "account_no": "1234567890",
                      "bank_routing_no": "999"},
        )
        supplier_entity = ResolversAndValidators().resolve_subsidiary_entity(
            company=company, entity_type=SubsidiaryEntityType.SUPPLIER, obj=supplier)

        bank, _ = Bank.objects.get_or_create(
            company=company, name="Demo Commercial Bank",
            defaults={"short_name": "DCB", "swift_code": "DCBLBDDH", "country": "Bangladesh",
                      "status": BankStatus.ACTIVE, "created_by": employee},
        )
        branch, _ = BankBranch.objects.get_or_create(
            bank=bank, branch_code="GUL01", defaults={"branch_name": "Gulshan Branch"},
        )
        bank_account, _ = BankAccount.objects.get_or_create(
            bank=bank, account_number="0011223344",
            defaults={"company": company, "branch": branch, "tagged_ledger_account": a["bank_cash"],
                      "currency": currency, "branch_name": "Gulshan Branch",
                      "account_name": "Operating Account", "account_type": "current_account",
                      "address": "Gulshan, Dhaka", "city": "Dhaka", "zip_code": "1212",
                      "opening_date": date(today.year, 1, 1), "status": BankAccountStatus.ACTIVE,
                      "created_by": employee},
        )

        # Cheque book + leaves
        existing_book = bank_account.chequebook_set.first() if hasattr(bank_account, 'chequebook_set') else None
        from accounting.cheque_management.models import ChequeBook
        book = ChequeBook.objects.filter(bank_account=bank_account, cheque_book_no="CHQBK-001").first()
        if not book:
            book = ChequeBookService().create_book({
                "bank_account": str(bank_account.pk), "cheque_book_no": "CHQBK-001",
                "cheque_book_name": "Demo Cheque Book", "prefix": "CHQ",
                "first_page_number": 100001, "last_page_number": 100050,
            })

        payable_id = self._seed_payable(company, supplier, currency, employee, a, purchase_journal, today)

        first_leaf = book.leaves.filter(status='AVAILABLE').order_by('numeric_number').first()

        ids = {
            "base_url": "http://localhost:8000",
            "company_id": str(company.pk),
            "company_reference_id": company.reference_id,
            "employee_id": employee.employee_id,
            "currency_id": str(currency.pk),
            "cost_center_id": str(cost_center.pk),
            "fiscal_period_id": str(period.pk),
            "bank_id": str(bank.pk),
            "bank_branch_id": str(branch.pk),
            "bank_account_id": str(bank_account.pk),
            "tagged_ledger_account_id": str(a["bank_cash"].pk),
            "ap_account_id": str(a["ap"].pk),
            "ar_account_id": str(a["ar"].pk),
            "interest_income_account_id": str(a["interest_income"].pk),
            "supplier_id": str(supplier.pk),
            "supplier_subsidiary_entity_id": str(supplier_entity.pk),
            "treasury_config_id": str(treasury_cfg.pk),
            "cheque_journal_id": str(cheque_journal.pk),
            "cheque_book_id": str(book.pk),
            "cheque_leaf_id": str(first_leaf.pk) if first_leaf else "",
            "project_id": str(project.pk),
            "payable_id": payable_id or "",
            "investment_account_id": str(a["investment"].pk),
            "loan_liability_account_id": str(a["loan_liability"].pk),
            "lc_margin_account_id": str(a["lc_margin"].pk),
            "commission_expense_account_id": str(a["commission_exp"].pk),
            "claim_expense_account_id": str(a["claim_exp"].pk),
            "interest_expense_account_id": str(a["interest_expense"].pk),
        }

        self.stdout.write(self.style.SUCCESS("\n=== Bank & Treasury demo seeded ==="))
        self.stdout.write(json.dumps(ids, indent=2))
        self.stdout.write(self.style.SUCCESS(
            "\nPaste these into apidog/bank_treasury_apidog.environment.json values.\n"))

    def _seed_payable(self, company, supplier, currency, employee, a, purchase_journal, today):
        """Build a minimal PO + APPROVED GRN + BILLED payable for a runnable vendor payment."""
        try:
            from datetime import timedelta
            from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
            from inventory_management.warehouse_management.models import Warehouse
            from inventory_management.manage_material_recieve.models import (
                GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
            )
            from procurement.purchase_order.models import (
                PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
            )
            from procurement.purchase_payable.models import (
                PurchasePayableRecord, PurchasePayableLineItem, PayableStatus,
            )

            existing = PurchasePayableRecord.objects.filter(
                company=company, purchase_order__po_no="BTD-PO-001").first()
            if existing:
                return str(existing.pk)

            uom, _ = UnitOfMeasure.objects.get_or_create(company=company, name="Pieces",
                                                         defaults={"symbol": "pcs"})
            category, _ = ItemCategory.objects.get_or_create(
                company=company, code="BTD-CAT",
                defaults={"name": "BTD Category", "inventory_account": a["clearing"]})
            sub_category, _ = ItemSubCategory.objects.get_or_create(category=category, name="BTD Sub")
            item, _ = Item.objects.get_or_create(
                company=company, sku="BTD-SKU-01",
                defaults={"sub_category": sub_category, "name": "Demo Item",
                          "base_uom": uom, "purchase_uom": uom, "sale_uom": uom})
            warehouse, _ = Warehouse.objects.get_or_create(code="BTD-WH", defaults={"name": "BTD Warehouse"})

            po = PurchaseOrder.objects.filter(po_no="BTD-PO-001").first()
            if not po:
                po = PurchaseOrder(
                    company=company,
                    po_no="BTD-PO-001", supplier=supplier, purchase_currency=currency,
                    exchange_currency=currency, exchange_rate=Decimal("1.000"), purchaser=employee,
                    created_by=employee, expected_delivery_date=today + timedelta(days=7),
                    delivery_address="Dhaka", status=PurchaseOrderStatusChoices.FULLY_RECEIVED)
                po.save()
                po_line = PurchaseOrderLineItems.objects.create(
                    purchase_order=po, line_no=1, item=item, order_unit=uom,
                    ordered_quantity=Decimal("10.000"), unit_price=Decimal("1000.000"),
                    received_quantity=Decimal("10.000"), created_by=employee)
            else:
                po_line = po.purchaseorderlineitems_set.first()

            grn = GoodsReceiptNote(
                purchase_order=po, warehouse=warehouse, challan_no="BTD-CHN-001",
                receive_date=today, received_by=employee, created_by=employee,
                status=GoodsReceiptNoteStatus.APPROVED, approved_by=employee)
            grn.save()
            grn_line = GoodsReceiptNoteLineItem.objects.create(
                grn=grn, line_no=1, po_line_item=po_line, received_quantity=Decimal("10.000"),
                accepted_quantity=Decimal("10.000"), created_by=employee)

            gross = Decimal("10000.000")
            payable = PurchasePayableRecord.objects.create(
                company=company, grn=grn, purchase_order=po, supplier=supplier,
                gross_amount=gross, tax_amount=Decimal("0"), landed_cost_amount=Decimal("0"),
                total_amount=gross, currency=currency, exchange_rate=Decimal("1"),
                total_amount_base=gross, settled_amount=Decimal("0"),
                status=PayableStatus.BILLED, ap_account=a["ap"], is_system_created=True,
                created_by=employee)
            PurchasePayableLineItem.objects.create(
                payable_record=payable, line_no=1, grn_line=grn_line, po_line=po_line, item=item,
                accepted_quantity=Decimal("10.000"), unit_cost=Decimal("1000.000000"),
                gross_amount=gross, line_total=gross)
            GoodsReceiptNote.objects.filter(pk=grn.pk).update(purchase_payable=payable)
            return str(payable.pk)
        except Exception as exc:  # pragma: no cover - procurement schema drift safety
            self.stdout.write(self.style.WARNING(f"Skipped payable seed: {exc}"))
            return None
