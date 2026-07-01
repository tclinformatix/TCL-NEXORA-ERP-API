"""
Planning & Forecasting models package.

Models are grouped by domain into sub-modules and re-exported here so the rest
of the codebase can keep importing from ``planning_and_forecasting.models``.
"""

from .calendar import (
    Calendar,
    CalendarWorkday,
    CalendarHoliday,
    CalendarShift,
)
from .definition import (
    Portfolio,
    Program,
    ProgramProject,
    BusinessUnit,
    ProjectCategory,
    StrategicGoal,
    ProjectStrategicAlignment,
    ProjectPlanningProfile,
    PlanningTemplate,
    PlanningTemplateItem,
)
from .scope import (
    ScopeBaseline,
    Deliverable,
    ScopeItem,
    ScopeChangeRequest,
    ScopeChangeLine,
)
from .schedule_core import (
    ProjectSchedule,
    ScheduleTask,
    TaskDependency,
    ResourceAssignment,
    Milestone,
    TaskProgressLog,
    ForecastSnapshot,
    TaskBaselineSnapshot,
    PlanVariance,
)
from .resource_core import (
    Resource,
    Team,
    TeamMember,
    Skill,
    ResourceSkill,
    ResourceRate,
    ResourceAvailability,
    ResourceShift,
    CapacityPlan,
    CapacityBucket,
    ResourceUtilisationFact,
    ResourceConflict,
    ResourceRecommendation,
)
from .budget import (
    ProjectBudget,
    BudgetVersion,
    BudgetCategory,
    BudgetLine,
    BudgetCostCenterAllocation,
    BudgetActualLink,
    BudgetVariance,
    CashflowPlan,
    CashflowBucket,
    RollingForecast,
)
from .forecast import (
    ScheduleAnalysis,
    TaskScheduleResult,
    TaskEstimate,
    BurnSeries,
    MilestonePrediction,
    DelayEvent,
    SimulationRun,
)
from .risk import (
    RiskMatrixConfig,
    RiskCategory,
    Risk,
    RiskResponse,
    RiskEscalation,
    Issue,
    Assumption,
    Constraint,
    PlanningDependency,
    RootCauseAnalysis,
    LessonLearned,
)
from .stakeholder import (
    Stakeholder,
    Comment,
    Mention,
    Notification,
    CommunicationPlan,
    CommunicationActivity,
    Meeting,
    MeetingAttendee,
    MeetingActionItem,
    DecisionLog,
    DocumentReview,
    DocumentSignature,
    StakeholderEscalation,
)
from .quality import (
    QualityStandard,
    QualityPlan,
    AcceptanceCriterion,
    Defect,
    InspectionPlan,
    InspectionItem,
    TestPlan,
    TestCase,
    Inspection,
    Checklist,
    ChecklistItem,
    ChecklistRun,
    ChecklistResult,
    NonConformanceReport,
    CorrectivePreventiveAction,
    AuditFinding,
    QualityKPISnapshot,
)
from .dashboard import (
    DashboardKPISnapshot,
    KPIThresholdConfig,
    DashboardDefinition,
    DashboardWidget,
)
from .report import (
    ReportDefinition,
    ReportSchedule,
    ReportSnapshot,
    ReportExportLog,
)
from .ai import (
    FeatureSet,
    FeatureVector,
    ForecastModelRegistry,
    Prediction,
    Insight,
    PredictionAccuracy,
    AIAlertRule,
)
# Phase 11 — Construction Contract, Site Execution & WIP
from .construction_config import (
    ConstructionAccountingConfig,
)
from .wip import (
    WIPEntry,
    WIPBalance,
    WIPEntryStatus,
    WIPReliefDocument,
    WIPReliefLine,
)
from .construction_contract import (
    Contract,
    ContractMilestone,
    VariationOrder,
    VariationOrderLine,
)
from .construction_subcontract import (
    SubcontractPackage,
    SubcontractBOQLine,
    WorkOrder,
    MaterialIssueToSubcontractor,
)
from .construction_site import (
    WorkMeasurement,
)
from .construction_site_exec import (
    MaterialReconciliation,
    EquipmentLog,
    DailyProgressReport,
    DPRLine,
    ProductivityNorm,
)
from .construction_finance import (
    RetentionLedger,
    AdvancePayment,
    AdvanceRecoverySchedule,
    PriceEscalation,
)
from .construction_billing import (
    InterimPaymentCertificate,
    BillingMeasurement,
    RevenueRecognitionRun,
    SubcontractorRABill,
)

__all__ = [
    # calendar
    'Calendar', 'CalendarWorkday', 'CalendarHoliday', 'CalendarShift',
    # definition
    'Portfolio', 'Program', 'ProgramProject', 'BusinessUnit', 'ProjectCategory',
    'StrategicGoal', 'ProjectStrategicAlignment', 'ProjectPlanningProfile',
    'PlanningTemplate', 'PlanningTemplateItem',
    # scope
    'ScopeBaseline', 'Deliverable', 'ScopeItem', 'ScopeChangeRequest', 'ScopeChangeLine',
    # schedule core
    'ProjectSchedule', 'ScheduleTask', 'TaskDependency', 'ResourceAssignment',
    'Milestone', 'TaskProgressLog', 'ForecastSnapshot',
    'TaskBaselineSnapshot', 'PlanVariance',
    # resource core (Phase 2)
    'Resource', 'Team', 'TeamMember', 'Skill', 'ResourceSkill', 'ResourceRate',
    'ResourceAvailability', 'ResourceShift',
    'CapacityPlan', 'CapacityBucket', 'ResourceUtilisationFact', 'ResourceConflict',
    'ResourceRecommendation',
    # budget (Phase 3)
    'ProjectBudget', 'BudgetVersion', 'BudgetCategory', 'BudgetLine', 'BudgetCostCenterAllocation',
    'BudgetActualLink', 'BudgetVariance',
    'CashflowPlan', 'CashflowBucket', 'RollingForecast',
    # schedule forecast (Phase 4)
    'ScheduleAnalysis', 'TaskScheduleResult', 'TaskEstimate',
    'BurnSeries', 'MilestonePrediction', 'DelayEvent', 'SimulationRun',
    # risk management (Phase 5)
    'RiskMatrixConfig', 'RiskCategory', 'Risk', 'RiskResponse', 'RiskEscalation',
    'Issue', 'Assumption', 'Constraint', 'PlanningDependency', 'RootCauseAnalysis', 'LessonLearned',
    # stakeholder management (Phase 6)
    'Stakeholder', 'Comment', 'Mention', 'Notification',
    'CommunicationPlan', 'CommunicationActivity',
    'Meeting', 'MeetingAttendee', 'MeetingActionItem', 'DecisionLog',
    'DocumentReview', 'DocumentSignature', 'StakeholderEscalation',
    # quality planning (Phase 7)
    'QualityStandard', 'QualityPlan', 'AcceptanceCriterion', 'Defect',
    'InspectionPlan', 'InspectionItem', 'TestPlan', 'TestCase', 'Inspection',
    'Checklist', 'ChecklistItem', 'ChecklistRun', 'ChecklistResult',
    'NonConformanceReport', 'CorrectivePreventiveAction', 'AuditFinding',
    'QualityKPISnapshot',
    # dashboard engine (Phase 8)
    'DashboardKPISnapshot', 'KPIThresholdConfig',
    'DashboardDefinition', 'DashboardWidget',
    # reporting engine (Phase 9)
    'ReportDefinition', 'ReportSchedule', 'ReportSnapshot', 'ReportExportLog',
    # AI forecast engine (Phase 10)
    'FeatureSet', 'FeatureVector', 'ForecastModelRegistry', 'Prediction',
    'Insight', 'PredictionAccuracy', 'AIAlertRule',
    # construction contract, site execution & WIP (Phase 11)
    'ConstructionAccountingConfig',
    'WIPEntry', 'WIPBalance', 'WIPEntryStatus', 'WIPReliefDocument', 'WIPReliefLine',
    'Contract', 'ContractMilestone', 'VariationOrder', 'VariationOrderLine',
    'SubcontractPackage', 'SubcontractBOQLine', 'WorkOrder', 'MaterialIssueToSubcontractor',
    'WorkMeasurement',
    'MaterialReconciliation', 'EquipmentLog', 'DailyProgressReport', 'DPRLine', 'ProductivityNorm',
    'RetentionLedger', 'AdvancePayment', 'AdvanceRecoverySchedule', 'PriceEscalation',
    'InterimPaymentCertificate', 'BillingMeasurement', 'RevenueRecognitionRun', 'SubcontractorRABill',
]
