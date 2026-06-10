"""Tests for Phase 3-4 modules: treasury, loan, LC, BG, EFT, cash mgmt, forecast, FX, parsers."""

import io
from decimal import Decimal

from django.core.exceptions import ValidationError

from tests.bank_treasury.base import BankTreasuryBase, TODAY


# ── Treasury ──────────────────────────────────────────────────────────────────
class TestTreasury(BankTreasuryBase):
    def setUp(self):
        from accounting.treasury_management.utils.treasury_service import TreasuryService
        self.svc = TreasuryService()

    def _inst(self):
        return self.svc.create_instrument({
            'instrument_type': 'FD', 'principal': '100000.000', 'rate': '12.0000',
            'start_date': TODAY.isoformat(),
            'maturity_date': TODAY.replace(month=12, day=31).isoformat(),
            'bank_account': str(self.bank_account.pk), 'currency': self.currency_id_for_test(),
            'gl_asset_account': str(self.investment.pk),
            'interest_income_account': str(self.interest_income.pk)}, self.employee)

    def currency_id_for_test(self):
        return self.currency.pk

    def test_place_moves_bank_to_investment(self):
        inst = self._inst()
        self.svc.place(inst, self.employee)
        inst.refresh_from_db()
        self.assertEqual(inst.status, 'ACTIVE')
        self.assertEqual(self.gl_balance(), Decimal("-100000.000"))  # bank funded the FD

    def test_accrue_and_mature(self):
        inst = self._inst()
        self.svc.place(inst, self.employee)
        from datetime import timedelta
        self.svc.accrue(inst, (TODAY + timedelta(days=30)).isoformat(), self.employee)
        inst.refresh_from_db()
        self.assertGreater(inst.accrued_interest, Decimal("0"))
        self.svc.mature(inst, self.employee)
        inst.refresh_from_db()
        self.assertEqual(inst.status, 'MATURED')
        # bank gets back principal + accrued
        self.assertEqual(self.gl_balance(), inst.accrued_interest)


# ── Loan ──────────────────────────────────────────────────────────────────────
class TestLoan(BankTreasuryBase):
    def setUp(self):
        from accounting.loan_management.utils.loan_service import LoanService
        self.svc = LoanService()

    def _loan(self, rate_type='FIXED'):
        return self.svc.create_loan({
            'principal': '120000.000', 'rate': '12.0000', 'rate_type': rate_type,
            'disbursement_date': TODAY.isoformat(), 'tenor_months': 12,
            'bank_account': str(self.bank_account.pk), 'currency': self.currency.pk,
            'gl_loan_liability_account': str(self.loan_liability.pk),
            'gl_interest_expense_account': str(self.interest_expense.pk)}, self.employee)

    def test_schedule_generated(self):
        loan = self._loan()
        self.assertEqual(loan.schedule.count(), 12)

    def test_disburse_credits_liability_and_funds_bank(self):
        loan = self._loan()
        self.svc.approve(loan, self.employee)
        self.svc.disburse(loan, self.employee)
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'ACTIVE')
        self.assertEqual(self.gl_balance(), Decimal("120000.000"))

    def test_accrue_and_repay(self):
        loan = self._loan()
        self.svc.approve(loan, self.employee)
        self.svc.disburse(loan, self.employee)
        from datetime import timedelta
        self.svc.accrue(loan, (TODAY + timedelta(days=30)).isoformat(), self.employee)
        loan.refresh_from_db()
        self.assertGreater(loan.accrued_interest, Decimal("0"))
        self.svc.repay(loan, "10000.000", TODAY.isoformat(), self.employee)
        loan.refresh_from_db()
        self.assertLess(loan.outstanding_principal, Decimal("120000.000"))

    def test_floating_rate_reamortizes(self):
        loan = self._loan('FLOATING')
        first = loan.schedule.first().interest_due
        self.svc.set_floating_rate(loan, "24.0000", self.employee)
        loan.refresh_from_db()
        self.assertNotEqual(loan.schedule.first().interest_due, first)


# ── Trade finance ─────────────────────────────────────────────────────────────
class TestTradeFinance(BankTreasuryBase):
    def setUp(self):
        from accounting.trade_finance.utils.trade_finance_service import LCService, BGService
        self.lc = LCService()
        self.bg = BGService()

    def test_lc_issue_and_settle(self):
        lc = self.lc.create_lc({
            'beneficiary_name': 'Exporter', 'issuing_bank_account': str(self.bank_account.pk),
            'amount': '50000.000', 'currency': self.currency.pk, 'margin_amount': '10000.000',
            'commission': '500.000', 'margin_account': str(self.lc_margin.pk),
            'commission_expense_account': str(self.commission_exp.pk),
            'settlement_account': str(self.ap.pk)}, self.employee)
        self.lc.approve(lc, self.employee)
        self.lc.issue(lc, TODAY.isoformat(), self.employee)
        lc.refresh_from_db()
        self.assertEqual(lc.status, 'ISSUED')
        # margin 10000 + commission 500 left the bank
        self.assertEqual(self.gl_balance(), Decimal("-10500.000"))
        self.lc.settle(lc, TODAY.isoformat(), self.employee)
        lc.refresh_from_db()
        self.assertEqual(lc.status, 'SETTLED')

    def test_bg_issue_claim_release(self):
        bg = self.bg.create_bg({
            'bg_type': 'PERFORMANCE', 'beneficiary_name': 'Client',
            'issuing_bank_account': str(self.bank_account.pk), 'amount': '30000.000',
            'currency': self.currency.pk, 'margin_amount': '5000.000', 'commission': '300.000',
            'margin_account': str(self.lc_margin.pk),
            'commission_expense_account': str(self.commission_exp.pk),
            'claim_expense_account': str(self.claim_exp.pk)}, self.employee)
        self.bg.issue(bg, TODAY.isoformat(), self.employee)
        self.assertEqual(self.gl_balance(), Decimal("-5300.000"))  # margin + commission
        self.bg.claim(bg, {'claim_date': TODAY.isoformat(), 'amount': '2000.000'}, self.employee)
        bg.refresh_from_db()
        self.assertEqual(bg.status, 'CLAIMED')
        self.bg.release(bg, TODAY.isoformat(), self.employee)
        bg.refresh_from_db()
        self.assertEqual(bg.status, 'RELEASED')


# ── FX revaluation ────────────────────────────────────────────────────────────
class TestFX(BankTreasuryBase):
    def setUp(self):
        from accounting.fx_management.utils.fx_revaluation_service import FXRevaluationService
        self.svc = FXRevaluationService()

    def test_asset_gain(self):
        run = self.svc.create_run(self.company, {'run_date': TODAY.isoformat(), 'kind': 'UNREALIZED'}, self.employee)
        line = self.svc.add_line(run, {
            'account': str(self.bank_cash2.pk), 'currency': self.currency.pk,
            'foreign_balance': '1000.000', 'old_rate': '100.000000', 'new_rate': '110.000000'}, self.employee)
        # asset, rate up by 10 → gain 10,000
        self.assertEqual(line.gain_loss, Decimal("10000.000"))
        run.refresh_from_db()
        self.assertEqual(run.total_gain_loss, Decimal("10000.000"))
        self.svc.post_run(run, self.employee)
        run.refresh_from_db()
        self.assertEqual(run.status, 'POSTED')


# ── EFT ────────────────────────────────────────────────────────────────────────
class TestEFT(BankTreasuryBase):
    def setUp(self):
        from accounting.electronic_banking.utils.eft_service import EFTService
        from accounting.payment_management.utils.payment_service import PaymentService
        self.svc = EFTService()
        self.pay = PaymentService()

    def _approved_payment(self):
        from accounting.payment_management.models import PaymentType, PaymentMethod
        payable = self.make_payable("5000.000")
        p = self.pay.create_payment({
            'payment_type': PaymentType.VENDOR, 'supplier': str(self.supplier.pk),
            'bank_account': str(self.bank_account.pk), 'payment_method': PaymentMethod.EFT,
            'amount': '5000.000', 'payment_date': TODAY.isoformat(),
            'allocations': [{'purchase_payable': str(payable.pk), 'allocated_amount': '5000.000'}]},
            self.employee)
        self.pay.submit(p, self.employee)
        self.pay.approve(p, self.employee2)
        return p

    def test_generate_and_settle(self):
        p = self._approved_payment()
        inst = self.svc.generate({
            'bank_account': str(self.bank_account.pk), 'channel': 'BEFTN',
            'file_format': 'BEFTN_CSV', 'payments': [str(p.pk)]}, self.employee)
        self.assertIn('BEFTN', inst.generated_content or inst.file_ref)
        self.assertEqual(inst.item_count, 1)
        self.svc.transmit(inst)
        self.svc.settle(inst, 'SETTLE-REF-1', self.employee2)
        inst.refresh_from_db(); p.refresh_from_db()
        self.assertEqual(inst.status, 'SETTLED')
        self.assertEqual(p.status, 'POSTED')


# ── Cash management ───────────────────────────────────────────────────────────
class TestCashManagement(BankTreasuryBase):
    def setUp(self):
        from accounting.cash_management.utils.cash_position_service import CashPositionService
        from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
        from accounting.bank_management.models import BankTransactionType
        self.svc = CashPositionService()
        txn = BankTransactionService()
        d = txn.create_draft({'bank_account': str(self.bank_account.pk),
                              'txn_type': BankTransactionType.DEPOSIT, 'txn_date': TODAY.isoformat(),
                              'amount': '10000.000', 'counterparty_account': str(self.interest_income.pk)},
                             self.employee)
        txn.submit(d, self.employee); txn.post(d, self.employee)

    def test_available_subtracts_restricted(self):
        from accounting.cash_management.models import RestrictedCashTag
        RestrictedCashTag.objects.create(bank_account=self.bank_account, reason="Lien", amount=Decimal("3000.000"))
        pos = self.svc.bank_position(self.bank_account)
        self.assertEqual(pos['gl_balance'], "10000.000")
        self.assertEqual(pos['restricted'], "3000.000")
        self.assertEqual(pos['available'], "7000.000")

    def test_company_position(self):
        pos = self.svc.company_position(self.company)
        self.assertEqual(pos['totals']['gl_balance'], "10000.000")


# ── Cash forecasting ──────────────────────────────────────────────────────────
class TestForecast(BankTreasuryBase):
    def test_generate_includes_ap_outflow(self):
        from accounting.cash_forecasting.utils.forecast_service import CashForecastService
        self.make_payable("8000.000")
        svc = CashForecastService()
        forecast = svc.generate(self.company, 'MONTHLY', TODAY.isoformat(), self.employee)
        summary = svc.summary(forecast)
        total_out = sum(Decimal(b['outflow']) for b in summary['buckets'])
        self.assertGreaterEqual(total_out, Decimal("8000.000"))


# ── Statement parsers ─────────────────────────────────────────────────────────
class TestParsers(BankTreasuryBase):
    def test_mt940(self):
        from accounting.bank_reconciliation.utils.importers import parse_statement
        data = (":20:STMT\n:25:12345\n:28C:1/1\n:60F:C260601BDT0,00\n"
                ":61:2606080608C1500,00NTRFNONREF\n:86:Customer deposit\n"
                ":61:2606090609D50,00NCHGNONREF\n:86:Service charge\n:62F:C260609BDT1450,00\n")
        rows = parse_statement(io.BytesIO(data.encode()), "MT940")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['amount'], Decimal("1500.00"))
        self.assertEqual(rows[1]['amount'], Decimal("-50.00"))

    def test_ofx(self):
        from accounting.bank_reconciliation.utils.importers import parse_statement
        data = ("<OFX><STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260608<TRNAMT>1500.00"
                "<FITID>X1<NAME>Deposit</STMTTRN>"
                "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260609<TRNAMT>-50.00<FITID>X2<NAME>Charge</STMTTRN></OFX>")
        rows = parse_statement(io.BytesIO(data.encode()), "OFX")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['amount'], Decimal("1500.00"))

    def test_camt053(self):
        from accounting.bank_reconciliation.utils.importers import parse_statement
        data = """<?xml version="1.0"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Ntry><Amt Ccy="BDT">1500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-06-08</Dt></BookgDt>
<NtryDtls><TxDtls><RmtInf><Ustrd>Deposit</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="BDT">50.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-06-09</Dt></BookgDt>
<NtryDtls><TxDtls><RmtInf><Ustrd>Charge</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>"""
        rows = parse_statement(io.BytesIO(data.encode()), "CAMT053")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['amount'], Decimal("1500.00"))
        self.assertEqual(rows[1]['amount'], Decimal("-50.00"))
