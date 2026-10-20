# procurement/models.py
#
# This file re-exports every model from procurement sub-packages so that
# Django's app registry registers them all under the 'procurement' app label.
#
# Without these imports, lazy FK string references such as
#   'procurement.RequestForQuotation'
#   'procurement.ComparisonLineAward'
# cannot be resolved and Django raises fields.E307 during system checks.
#
# Import order respects intra-package dependencies:
#   terms_and_conditions  ← no internal procurement deps
#   purchase_order        ← depends on terms_and_conditions
#   quotation             ← depends on purchase_order + terms_and_conditions
#   transaction_log       ← depends on all above (via lazy string refs)

from procurement.terms_and_conditions.models import TermsandConditions  # noqa: F401

from procurement.purchase_order.models import (  # noqa: F401
    RequisitionRaisedForPO,
    PurchaseOrderStatusChoices,
    PurchaseOrderSettlementMode,
    PurchaseOrder,
    PurchaseOrderChallan,
    PurchaseOrderLineItems,
    PurchaseOrderAdjustmentDirection,
    PurchaseOrderAdjustment,
)

from procurement.quotation.models import (  # noqa: F401
    RFQStatus,
    RequestForQuotation,
    RFQLineItem,
    SupplierQuotationStatus,
    SupplierQuotation,
    SupplierQuotationLineItems,
    QuotationComparisonStatus,
    SupplierQuotationComparison,
    ComparisonLineAward,
)

from procurement.transaction_log.models import (  # noqa: F401
    TransactionType,
    ProcurementTransactionLog,
)

from procurement.purchase_payable.models import (  # noqa: F401
    ProcurementAccountingConfig,
    PurchasePayableRecord,
    PurchasePayableLineItem,
    PayableStatus,
)

from procurement.purchase_debit_note.models import (  # noqa: F401
    ProcurementDebitNote,
    ProcurementDebitNoteLineItem,
    DebitNoteStatus,
    DebitNoteReasonType,
)

from procurement.vendor_bill.models import (  # noqa: F401
    VendorBill,
    VendorBillLineItem,
    VendorBillAdjustment,
    BillStatus,
    BillPaymentStatus,
    MatchStatus,
    BillType,
    ChargeType,
)

from procurement.vendor_advance.models import (  # noqa: F401
    VendorCreditKind,
    VendorCreditSource,
    VendorCreditStatus,
    VendorAdvance,
    AdjustmentStatus,
    VendorAdjustment,
    VendorAdjustmentLine,
    VendorAdjustmentStatusHistory,
)
