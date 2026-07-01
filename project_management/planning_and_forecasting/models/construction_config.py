"""
Planning & Forecasting — Phase 11 Construction accounting configuration.

One-per-company mapping of the GL accounts and journals the construction
contract / billing / WIP engines post into. Mirrors the existing
``procurement.ProcurementAccountingConfig`` / ``accounting.CompanyAccountingConfig``
pattern: the config never holds balances — it only points at the
``accounting.Account`` / ``accounting.Journal`` masters that ``PostingEngine`` uses.

Posting rails that read this config:
  * IPC (client interim payment certificate)  → Dr AR / Cr Revenue (+ retention
    receivable, advance received).
  * Subcontractor RA bill (hybrid AP adapter)  → Dr WIP/Subcontract / Cr AP
    (+ retention payable, advance-recovery clearing, AIT, VAT).
  * POC revenue recognition                    → Cr Revenue / Dr unbilled-receivable
    or Cr deferred-revenue (over/under-billing).
  * WIP relief                                 → Dr COGS / Cr WIP.

Per-``ItemCategory`` ``wip_account`` / ``cogs_account`` still win for material-issue
capitalization; the company-level accounts here are the controls + fallbacks and the
home for the contract-billing-specific accounts (AR, revenue, retention, advance,
deferred/unbilled).
"""

from django.db import models

from snapshot.models import CompanyModelSnapShot


class ConstructionAccountingConfig(models.Model):
    """One-per-company GL account + journal mapping for Phase 11 posting rails."""

    company = models.OneToOneField(
        CompanyModelSnapShot, on_delete=models.PROTECT,
        related_name='construction_accounting_config', primary_key=True,
    )

    # ── Client billing (IPC) — receivable side ───────────────────────────────
    ar_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ar_config',
        help_text='Accounts Receivable control (ASSET) debited when an IPC is certified.',
    )
    revenue_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_revenue_config',
        help_text='Contract Revenue (INCOME) credited on IPC billing / POC recognition.',
    )
    retention_receivable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_retention_receivable_config',
        help_text='Retention Receivable (ASSET) — client-withheld retention on IPCs, released per trigger.',
    )
    advance_received_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_advance_received_config',
        help_text='Mobilization Advance Received (LIABILITY) — client advance, recovered across IPCs.',
    )
    ait_receivable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ait_receivable_config',
        help_text='Advance income tax / TDS withheld by the client on IPC certification — an ASSET '
                  '(claimable against our tax liability). Debited so the IPC entry balances net of withholding.',
    )

    # ── POC revenue recognition — over/under-billing (P&L linkage) ────────────
    unbilled_receivable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_unbilled_config',
        help_text='Unbilled Receivable / Contract Asset (ASSET) when recognised revenue > billed (underbilled).',
    )
    deferred_revenue_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_deferred_revenue_config',
        help_text='Deferred Revenue / Contract Liability (LIABILITY) when billed > recognised (overbilled).',
    )

    # ── WIP / COGS (cost side) ────────────────────────────────────────────────
    wip_control_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_wip_control_config',
        help_text='WIP control (ASSET) — company fallback when an ItemCategory has no wip_account; subcontract WIP debit.',
    )
    cogs_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_cogs_config',
        help_text='Cost of Goods Sold / contract cost (EXPENSE) debited on WIP relief. Falls back to category cogs_account.',
    )

    # ── Subcontractor RA bill — payable side (hybrid AP adapter) ──────────────
    ap_control_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ap_control_config',
        help_text='Accounts Payable control (LIABILITY) credited with the net payable on subcontractor RA-bill certification.',
    )
    retention_payable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_retention_payable_config',
        help_text='Retention Payable (LIABILITY) — we withhold from subcontractor RA bills; released per trigger.',
    )
    material_recovery_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_material_recovery_config',
        help_text='Clearing for our material issued to a subcontractor and recovered on the RA bill '
                  '(credited on certification; falls back to wip_control_account).',
    )
    advance_recovery_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_advance_recovery_config',
        help_text='Subcontractor Advance / Advance-Recovery clearing (ASSET) — advance paid to SC, recovered on RA bills.',
    )
    ait_payable_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ait_payable_config',
        help_text='Withholding tax (AIT) payable (LIABILITY) credited on RA-bill certification.',
    )
    vat_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_vat_config',
        help_text='VAT account used on IPC / RA-bill tax legs.',
    )

    # ── Journals (PostingEngine routes auto-entries through these) ────────────
    ipc_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ipc_journal_config',
        help_text='SALES-category journal for auto-posted IPC (client billing) entries.',
    )
    ra_bill_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_ra_journal_config',
        help_text='PURCHASE-category journal for auto-posted subcontractor RA-bill entries.',
    )
    revenue_recognition_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='construction_revrec_journal_config',
        help_text='GENERAL-category journal for POC revenue-recognition and WIP-relief entries.',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Construction Accounting Config'
        verbose_name_plural = 'Construction Accounting Configs'

    def __str__(self):
        return f"Construction Config: {getattr(self.company, 'company_name', self.company_id)}"
