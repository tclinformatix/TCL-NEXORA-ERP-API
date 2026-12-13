"""
seed_planning_demo
==================
Idempotent demo data for the Planning & Forecasting module, built around ONE
real project so every P&F page has something to show.

Covers the module's phases in order: portfolio/programme structure, calendars,
scope, WBS + schedule, resources, budget + cashflow, forecasting, risk,
stakeholders, quality, dashboards/reports, AI, and the construction/WIP chain.

    python manage.py seed_planning_demo --project PMP10201
    python manage.py seed_planning_demo --project PMP10201 --flush

Re-running without --flush updates in place; nothing is duplicated.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounting.models import Currency
from project_management.models import Project
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.planning_and_forecasting import models as M

TAG = "PFDEMO"


class Command(BaseCommand):
    help = "Seed idempotent Planning & Forecasting demo data for one project."

    def add_arguments(self, parser):
        parser.add_argument('--project', required=True,
                            help='project_code to attach the demo data to')
        parser.add_argument('--flush', action='store_true',
                            help='Delete previously seeded demo rows for this project first')

    # ------------------------------------------------------------------
    @transaction.atomic
    def handle(self, *args, **opts):
        code = opts['project']
        try:
            self.project = Project.objects.select_related('project_type__company').get(project_code=code)
        except Project.DoesNotExist:
            raise CommandError(f"No project with code {code!r}")

        self.company = self.project.project_type.company
        self.employees = list(
            EmployeeModelSnapshot.objects.filter(company_reference_id=self.company.reference_id)[:12]
        )
        if not self.employees:
            raise CommandError(f"No employee snapshots for company {self.company.company_name!r}")
        self.emp = self.employees[0]
        self.today = date.today()
        self.counts = {}

        if opts['flush']:
            self._flush()

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Seeding P&F demo for {self.project.project_code} — {self.project.project_name} "
            f"({self.company.company_name})"))

        for label, fn in [
            ('structure', self.seed_structure),
            ('calendar', self.seed_calendar),
            ('scope', self.seed_scope),
            ('schedule', self.seed_schedule),
            ('resources', self.seed_resources),
            ('budget', self.seed_budget),
            ('forecast', self.seed_forecast),
            ('risk', self.seed_risk),
            ('stakeholders', self.seed_stakeholders),
            ('quality', self.seed_quality),
            ('construction', self.seed_construction),
            ('dashboard', self.seed_dashboard),
        ]:
            before = dict(self.counts)
            fn()
            made = {k: v for k, v in self.counts.items() if before.get(k) != v}
            self.stdout.write(f"  {label:<14} " + ', '.join(f"{k}={v}" for k, v in sorted(made.items())))

        self.stdout.write(self.style.SUCCESS(
            f"\nDone. {sum(self.counts.values())} rows across {len(self.counts)} models."))

    # ------------------------------------------------------------------
    def _n(self, model, obj):
        self.counts[model] = self.counts.get(model, 0) + 1
        return obj

    def _get(self, Model, defaults=None, **kw):
        obj, created = Model.objects.get_or_create(defaults=defaults or {}, **kw)
        self.counts[Model.__name__] = self.counts.get(Model.__name__, 0) + 1
        return obj

    def _emp(self, i):
        return self.employees[i % len(self.employees)]

    def _flush(self):
        """Remove the rows this command created for this project, newest-first."""
        p, c = self.project, self.company
        # Construction first: measurements, bills and WIP all point back at the
        # schedule and the contract, so deleting those before their children
        # trips PROTECT.
        M.BillingMeasurement.objects.filter(work_measurement__project=p).delete()
        M.WorkMeasurement.objects.filter(project=p).delete()
        M.PriceEscalation.objects.filter(contract__project=p).delete()
        M.RetentionLedger.objects.filter(contract__project=p).delete()
        M.AdvanceRecoverySchedule.objects.filter(advance__contract__project=p).delete()
        M.AdvancePayment.objects.filter(contract__project=p).delete()
        M.InterimPaymentCertificate.objects.filter(contract__project=p).delete()
        M.RevenueRecognitionRun.objects.filter(contract__project=p).delete()
        M.SubcontractorRABill.objects.filter(package__project=p).delete()
        M.MaterialIssueToSubcontractor.objects.filter(package__project=p).delete()
        M.WorkOrder.objects.filter(project=p).delete()
        M.SubcontractBOQLine.objects.filter(package__project=p).delete()
        M.SubcontractPackage.objects.filter(project=p).delete()
        M.VariationOrderLine.objects.filter(variation_order__contract__project=p).delete()
        M.VariationOrder.objects.filter(contract__project=p).delete()
        M.ContractMilestone.objects.filter(contract__project=p).delete()
        M.WIPReliefLine.objects.filter(document__project=p).delete()
        M.WIPReliefDocument.objects.filter(project=p).delete()
        M.WIPEntry.objects.filter(project=p).delete()
        M.WIPBalance.objects.filter(project=p).delete()
        M.Contract.objects.filter(project=p).delete()
        M.DPRLine.objects.filter(dpr__project=p).delete()
        M.DailyProgressReport.objects.filter(project=p).delete()
        M.EquipmentLog.objects.filter(project=p).delete()
        M.MaterialReconciliation.objects.filter(project=p).delete()
        M.ProductivityNorm.objects.filter(boq_line__boq_header__project=p).delete()
        M.QualityKPISnapshot.objects.filter(project=p).delete()
        M.ResourceAssignment.objects.filter(task__schedule__project=p).delete()
        M.TaskDependency.objects.filter(predecessor__schedule__project=p).delete()
        M.Milestone.objects.filter(schedule__project=p).delete()
        # `parent_task` is PROTECT, so summaries cannot go until their children
        # have. Deepest-first rather than one pass.
        for _ in range(8):
            qs = M.ScheduleTask.objects.filter(schedule__project=p, subtasks__isnull=True)
            if not qs.exists():
                break
            qs.delete()
        M.ScheduleTask.objects.filter(schedule__project=p).delete()
        M.ProjectSchedule.objects.filter(project=p).delete()
        M.ScopeItem.objects.filter(scope_baseline__project=p).delete()
        M.Deliverable.objects.filter(project=p).delete()
        M.ScopeBaseline.objects.filter(project=p).delete()
        M.CashflowBucket.objects.filter(plan__budget__project=p).delete()
        M.CashflowPlan.objects.filter(budget__project=p).delete()
        M.RollingForecast.objects.filter(budget__project=p).delete()
        M.BudgetLine.objects.filter(version__budget__project=p).delete()
        M.BudgetVersion.objects.filter(budget__project=p).delete()
        M.ProjectBudget.objects.filter(project=p).delete()
        M.ForecastSnapshot.objects.filter(schedule__project=p).delete()
        M.DelayEvent.objects.filter(schedule__project=p).delete()
        M.RiskResponse.objects.filter(risk__project=p).delete()
        M.Risk.objects.filter(project=p).delete()
        M.Issue.objects.filter(project=p).delete()
        M.Assumption.objects.filter(project=p).delete()
        M.Constraint.objects.filter(project=p).delete()
        M.PlanningDependency.objects.filter(project=p).delete()
        M.LessonLearned.objects.filter(project=p).delete()
        M.Stakeholder.objects.filter(project=p).delete()
        M.QualityPlan.objects.filter(project=p).delete()
        M.Defect.objects.filter(company=c, defect_ref__startswith=TAG).delete()
        M.ProjectStrategicAlignment.objects.filter(project=p).delete()
        M.ProjectPlanningProfile.objects.filter(project=p).delete()
        M.ProgramProject.objects.filter(project=p).delete()
        self.stdout.write(self.style.WARNING("  flushed previous demo rows"))

    # ================= Phase 1 — portfolio / programme structure =========
    def seed_structure(self):
        c = self.company
        self.portfolio = self._get(
            M.Portfolio, company=c, code=f"{TAG}-PF1",
            defaults=dict(name="Infrastructure Portfolio", owner=self.emp, status='active',
                          description="Roads, bridges and civil works.",
                          start_date=self.today - timedelta(days=365),
                          end_date=self.today + timedelta(days=730), created_by=self.emp))
        self.program = self._get(
            M.Program, company=c, code=f"{TAG}-PG1",
            defaults=dict(portfolio=self.portfolio, name="Roads & Highways Programme",
                          manager=self._emp(1), status='active',
                          strategic_intent="Deliver the national road upgrade tranche on time and on budget.",
                          created_by=self.emp))
        self._get(M.ProgramProject, program=self.program, project=self.project,
                  defaults=dict(sort_order=1))

        for i, (nm, cd) in enumerate([("Civil Works", "CIVIL"), ("Structures", "STRUCT")]):
            self._get(M.BusinessUnit, company=c, code=f"{TAG}-{cd}",
                      defaults=dict(name=nm, head=self._emp(i + 2), is_active=True))
        for nm, cd in [("Roadworks", "ROAD"), ("Bridgeworks", "BRIDGE")]:
            self._get(M.ProjectCategory, company=c, code=f"{TAG}-{cd}",
                      defaults=dict(name=nm, is_active=True))

        for i, (title, metric, val, unit) in enumerate([
            ("Cut schedule slippage", "Avg slippage", Decimal('5.00'), "%"),
            ("Hold margin above 12%", "Gross margin", Decimal('12.00'), "%"),
        ]):
            self._get(M.StrategicGoal, company=c, portfolio=self.portfolio, title=f"{title}",
                      defaults=dict(target_metric=metric, target_value=val, unit=unit,
                                    target_date=self.today + timedelta(days=365),
                                    status='active', created_by=self.emp))

        self.profile = self._get(
            M.ProjectPlanningProfile, project=self.project,
            defaults=dict(priority='high', health='amber'))
        self._get(M.ProjectStrategicAlignment, project=self.project,
                  strategic_goal=M.StrategicGoal.objects.filter(portfolio=self.portfolio).first(),
                  defaults=dict(contribution_weight=Decimal('40.00')))

    # ================= Phase 1 — calendars ================================
    def seed_calendar(self):
        self.calendar = self._get(
            M.Calendar, company=self.company, name=f"{TAG} Site Calendar",
            defaults=dict(calendar_type='project'))
        for wd in range(0, 5):  # Mon–Fri
            self._get(M.CalendarWorkday, calendar=self.calendar, weekday=wd,
                      defaults=dict(is_working=True))
        for nm, d in [("New Year", date(self.today.year, 1, 1)),
                      ("Independence Day", date(self.today.year, 3, 26)),
                      ("Victory Day", date(self.today.year, 12, 16))]:
            self._get(M.CalendarHoliday, calendar=self.calendar, date=d, defaults=dict(name=nm))

    # ================= Phase 1 — scope ====================================
    def seed_scope(self):
        self.baseline = self._get(
            M.ScopeBaseline, project=self.project, version_no=1,
            defaults=dict(title="Scope Baseline v1", status='approved', is_current=True))
        self.deliverables = []
        for nm, dtype in [("Earthworks & Subgrade", 'product'),
                          ("Pavement & Surfacing", 'product'),
                          ("Drainage Structures", 'product'),
                          ("As-Built Drawings", 'document')]:
            d = M.Deliverable.objects.filter(scope_baseline=self.baseline, name=nm).first()
            if not d:
                d = M.Deliverable(scope_baseline=self.baseline, project=self.project, name=nm,
                                  deliverable_type=dtype, status='planned',
                                  acceptance_criteria="Meets specification and passes inspection.")
                d.save()   # model mints the code
                self.counts['Deliverable'] = self.counts.get('Deliverable', 0) + 1
            self.deliverables.append(d)

        for i, (nm, inc) in enumerate([
            ("Site clearance and topsoil strip", 'in_scope'),
            ("Subgrade compaction to 95% MDD", 'in_scope'),
            ("Bituminous wearing course 50mm", 'in_scope'),
            ("Street lighting", 'out_of_scope'),
            ("Client provides land access by week 2", 'assumption'),
        ], start=1):
            self._get(M.ScopeItem, scope_baseline=self.baseline, code=f"SI-{i:03d}",
                      defaults=dict(name=nm, inclusion=inc,
                                    deliverable=self.deliverables[min(i - 1, len(self.deliverables) - 1)],
                                    estimated_effort_hours=Decimal('120.00'), sort_order=i))

    # ================= Phase 1 — WBS + schedule ===========================
    def seed_schedule(self):
        start = self.today - timedelta(days=60)
        self.schedule = self._get(
            M.ProjectSchedule, project=self.project, version=1,
            defaults=dict(title="Baseline Programme v1", status='active', baseline_type='current',
                          planning_start_date=start, planning_end_date=start + timedelta(days=300),
                          calendar=self.calendar, created_by=self.emp))

        # WBS code carries the hierarchy, and each work package names its summary
        # parent. Flat codes made the "WBS Tree" a flat list: the page indents by
        # the parent chain, and with no parents nothing indented.
        # (wbs_code, name, type, parent wbs_code, start offset, duration, % complete)
        spec = [
            ("1",   "Mobilisation",         'summary',      None,  0,   20, 100),
            ("1.1", "Site Establishment",   'work_package', "1",   0,   14, 100),
            ("2",   "Earthworks",           'summary',      None, 20,  120,  65),
            ("2.1", "Cut and Fill",         'work_package', "2",  20,   70,  80),
            ("2.2", "Subgrade Preparation", 'work_package', "2",  70,   50,  45),
            ("3",   "Drainage",             'summary',      None, 90,   90,  30),
            ("3.1", "Culvert Construction", 'work_package', "3",  90,   60,  35),
            ("4",   "Pavement",             'summary',      None,150,  120,   5),
            ("4.1", "Base Course",          'work_package', "4", 150,   60,  10),
            ("4.2", "Wearing Course",       'work_package', "4", 210,   60,   0),
        ]
        self.tasks = []
        by_code = {}
        for i, (code, nm, ttype, parent_code, offset, dur, pct) in enumerate(spec, start=1):
            ps = start + timedelta(days=offset)
            pe = ps + timedelta(days=dur)
            status = ('completed' if pct == 100 else 'in_progress' if pct else 'not_started')
            t = self._get(
                M.ScheduleTask, schedule=self.schedule, wbs_code=code,
                defaults=dict(task_name=nm, task_type=ttype, planned_start=ps, planned_end=pe,
                              progress_percentage=Decimal(pct), status=status, sort_order=i,
                              constraint_type='asap', planned_duration_days=dur,
                              parent_task=by_code.get(parent_code),
                              actual_start=ps if pct else None,
                              actual_end=pe if pct == 100 else None))
            by_code[code] = t
            self.tasks.append(t)

        # Summary-to-summary sequencing, named rather than indexed so reordering
        # the spec above cannot silently repoint a dependency.
        for pred, succ in [("1", "2"), ("2.1", "2.2"), ("2", "3"), ("3", "4"), ("4.1", "4.2")]:
            self._get(M.TaskDependency, predecessor=by_code[pred], successor=by_code[succ],
                      defaults=dict(dependency_type='FS', lag_days=0))

        for nm, mtype, offset, st in [
            ("Site Handover", 'contractual', 5, 'achieved'),
            ("Earthworks Complete", 'internal', 140, 'at_risk'),
            ("Road Open to Traffic", 'contractual', 300, 'upcoming'),
        ]:
            self._get(M.Milestone, schedule=self.schedule, name=nm,
                      defaults=dict(milestone_type=mtype, status=st,
                                    target_date=start + timedelta(days=offset)))

    # ================= Phase 2 — resources ================================
    def seed_resources(self):
        c = self.company
        self.skills = [
            self._get(M.Skill, company=c, code=f"{TAG}-{cd}", defaults=dict(name=nm))
            for nm, cd in [("Surveying", "SURV"), ("Paving", "PAVE"), ("Site Supervision", "SUP")]
        ]
        self.resources = []
        for i, (nm, rtype) in enumerate([
            ("Site Engineer — A. Rahman", 'personnel'),
            ("Foreman — K. Islam", 'personnel'),
            ("Surveyor — N. Haque", 'personnel'),
            ("Excavator CAT 320", 'machine'),
            ("Paver Vogele S1800", 'machine'),
        ]):
            emp = self._emp(i) if rtype == 'personnel' else None
            r = self._get(M.Resource, company=c, code=f"{TAG}-R{i+1:02d}",
                          defaults=dict(name=nm, resource_type=rtype, status='active',
                                        employee=emp,
                                        reference_source='snapshot_employee' if emp else 'internal',
                                        reference_id=emp.employee_id if emp else None,
                                        default_calendar=self.calendar,
                                        capacity_per_day=Decimal('8.00')))
            self.resources.append(r)
            if rtype == 'personnel':
                self._get(M.ResourceSkill, resource=r, skill=self.skills[i % len(self.skills)],
                          defaults=dict(proficiency='advanced', proficiency_score=3, source='manual'))
            self._get(M.ResourceRate, resource=r, rate_type='standard',
                      effective_from=self.today - timedelta(days=180),
                      defaults=dict(cost_basis='daily', source='manual',
                                    daily_rate=Decimal('4500.00') if rtype == 'personnel' else Decimal('18000.00'),
                                    hourly_rate=Decimal('560.00') if rtype == 'personnel' else Decimal('2250.00'),
                                    currency='BDT'))

        self.team = self._get(M.Team, company=c, code=f"{TAG}-T1",
                              defaults=dict(name="Road Package Crew", lead=self.emp, is_active=True))
        for r in self.resources[:3]:
            self._get(M.TeamMember, team=self.team, resource=r,
                      defaults=dict(allocation_default=Decimal('100.00'), role_in_team='member'))

        for i, t in enumerate(self.tasks[:6]):
            self._get(M.ResourceAssignment, task=t, resource=self.resources[i % len(self.resources)],
                      defaults=dict(role='responsible', booking_type='hard', status='confirmed',
                                    allocation_percentage=Decimal('80.00'),
                                    planned_hours=Decimal('160.00'), currency='BDT',
                                    assigned_from=t.planned_start, assigned_to=t.planned_end))

        for n in range(0, 20):
            d = self.today - timedelta(days=n)
            self._get(M.ResourceAvailability, resource=self.resources[0], date=d,
                      defaults=dict(available_hours=Decimal('8.00') if d.weekday() < 5 else Decimal('0.00'),
                                    reason='working' if d.weekday() < 5 else 'shift_off',
                                    source='calendar'))

    # ================= Phase 3 — budget ===================================
    def seed_budget(self):
        c = self.company
        bdt = Currency.objects.filter(company=c, code='BDT').first()
        cats = [self._get(M.BudgetCategory, company=c, code=f"{TAG}-{cd}",
                          defaults=dict(name=nm, cost_nature=nature))
                for nm, cd, nature in [("Labour", "LAB", 'opex'), ("Plant & Equipment", "PLANT", 'capex'),
                                       ("Materials", "MAT", 'opex'), ("Subcontract", "SUB", 'opex')]]

        self.budget = self._get(
            M.ProjectBudget, project=self.project, company=c, title="Project Budget 2026",
            defaults=dict(budget_class='mixed', status='active', base_currency=bdt,
                          code=f"{TAG}-BUD1", created_by=self.emp))
        self.version = self._get(
            M.BudgetVersion, budget=self.budget, version_no=1,
            defaults=dict(version_type='original', status='approved', is_current=True,
                          is_baseline=True, total_planned_cost=Decimal('118000000.00'),
                          approved_by=self.emp, created_by=self.emp))

        # Sized against the project's real BOQ (~133.3 M) less margin, not a
        # round invented figure: the WIP report divides cost incurred by the
        # forecast at completion, so a budget an order of magnitude below the
        # contract pinned percent-complete at 100% and made the whole
        # construction tab nonsense.
        lines = [("Site labour crew", 'labor', cats[0], '23900000'),
                 ("Excavator hire", 'equipment', cats[1], '14850000'),
                 ("Bitumen and aggregate", 'procurement', cats[2], '50900000'),
                 ("Drainage subcontract", 'subcontract', cats[3], '16950000'),
                 ("Site overheads", 'overhead', cats[0], '6600000'),
                 ("Contingency", 'contingency', cats[0], '4800000')]
        for i, (desc, ctype, cat, amt) in enumerate(lines, start=1):
            self._get(M.BudgetLine, version=self.version, sort_order=i, description=desc,
                      defaults=dict(cost_type=ctype, category=cat,
                                    cost_nature=cat.cost_nature, source='manual',
                                    quantity=Decimal('1.000'), currency=bdt,
                                    unit_rate=Decimal(amt), planned_amount=Decimal(amt),
                                    planned_amount_base=Decimal(amt)))

        plan = self._get(M.CashflowPlan, budget=self.budget, period='month',
                         defaults=dict(start_date=self.today - timedelta(days=90),
                                       end_date=self.today + timedelta(days=270)))
        base = (self.today.replace(day=1) - timedelta(days=90)).replace(day=1)
        for m in range(12):
            bd = (base.replace(day=1) + timedelta(days=32 * m)).replace(day=1)
            self._get(M.CashflowBucket, plan=plan, bucket_date=bd, cost_type='labor',
                      defaults=dict(outflow_amount=Decimal('1990000.00'),
                                    inflow_amount=Decimal('2650000.00'),
                                    net_amount=Decimal('660000.00'), source='plan'))

        self._get(M.RollingForecast, budget=self.budget, as_of_date=self.today,
                  defaults=dict(method='evm_cpi', bac_base=Decimal('118000000.00'),
                                eac_base=Decimal('127100000.00'),
                                etc_base=Decimal('87700000.00'),
                                estimate_to_finish=Decimal('87700000.00'),
                                actual_base=Decimal('39400000.00'),
                                cpi=Decimal('0.9282'), percent_complete=Decimal('42.00'),
                                confidence=Decimal('0.72'), created_by=self.emp))

    # ================= Phase 4 — forecasting ==============================
    def seed_forecast(self):
        self._get(M.ForecastSnapshot, schedule=self.schedule, snapshot_date=self.today,
                  defaults=dict(planned_value=Decimal('57240000.00'),
                                earned_value=Decimal('51410000.00'),
                                actual_cost=Decimal('39400000.00'),
                                schedule_performance_index=Decimal('0.8981'),
                                cost_performance_index=Decimal('0.9282'),
                                estimate_at_completion=Decimal('127100000.00'),
                                confidence=Decimal('0.72'),
                                overall_progress_percentage=Decimal('42.00'),
                                created_by=self.emp,
                                forecasted_end_date=self.schedule.planning_end_date + timedelta(days=28)))
        for nm, days, dtype in [("Late land handover", 12, 'approval'),
                                ("Monsoon rainfall above average", 9, 'weather')]:
            self._get(M.DelayEvent, schedule=self.schedule, description=f"{nm} — {days} days lost.",
                      defaults=dict(delay_type=dtype, expected_days=days, actual_days=days,
                                    start_date=self.today - timedelta(days=30),
                                    status='active', impact_on_critical=True,
                                    created_by=self.emp))

    # ================= Phase 5 — risk =====================================
    def seed_risk(self):
        c = self.company
        prob = [{'level': i, 'label': f'P{i}', 'value': v} for i, v in
                [(1, 0.1), (2, 0.3), (3, 0.5), (4, 0.7), (5, 0.9)]]
        imp = [{'level': i, 'label': f'I{i}', 'value': v} for i, v in
               [(1, 10), (2, 20), (3, 40), (4, 70), (5, 100)]]
        self._get(M.RiskMatrixConfig, company=c, name=f"{TAG} 5x5 Matrix",
                  defaults=dict(probability_levels=prob, impact_levels=imp, scoring='multiplicative',
                                is_default=True, threshold_low=Decimal('0'),
                                threshold_medium=Decimal('15'), threshold_high=Decimal('35'),
                                threshold_critical=Decimal('60')))
        cats = [self._get(M.RiskCategory, company=c, code=f"{TAG}-{cd}", defaults=dict(name=nm))
                for nm, cd in [("Weather", "WX"), ("Supply Chain", "SUP"), ("Regulatory", "REG")]]

        risks = [("Monsoon delays earthworks", 4, 4, 'high', 'threat', 'mitigate', 'in_treatment'),
                 ("Bitumen price escalation", 3, 4, 'high', 'threat', 'transfer', 'assessed'),
                 ("Utility diversion approval late", 3, 3, 'medium', 'threat', 'mitigate', 'identified'),
                 ("Early completion bonus", 2, 4, 'medium', 'opportunity', 'exploit', 'identified')]
        for i, (title, p, im, pri, rtype, strat, st) in enumerate(risks, start=1):
            r = self._get(M.Risk, company=c, risk_ref=f"{TAG}-R{i:03d}",
                          defaults=dict(project=self.project, level='project', title=title,
                                        category=cats[i % len(cats)], risk_type=rtype,
                                        probability_level=p, impact_level=im, priority=pri,
                                        status=st, response_strategy=strat,
                                        inherent_score=Decimal(p * im * 4),
                                        residual_score=Decimal(p * im * 3),
                                        schedule_impact_days=i * 3,
                                        cost_impact_amount=Decimal(str(250000 * i)),
                                        identified_date=self.today - timedelta(days=45),
                                        owner=self._emp(i)))
            self._get(M.RiskResponse, risk=r, response_kind='mitigation',
                      defaults=dict(action_description=f"Mitigation plan for: {title}",
                                    status='in_progress', approval_status='approved',
                                    effectiveness='medium', owner=self._emp(i),
                                    due_date=self.today + timedelta(days=30)))

        for i, (title, sev) in enumerate([("Culvert rebar shortage", 'high'),
                                          ("Access road blocked by locals", 'medium')], start=1):
            self._get(M.Issue, company=c, issue_ref=f"{TAG}-I{i:03d}",
                      defaults=dict(project=self.project, level='project', title=title,
                                    severity=sev, priority=sev, status='open',
                                    raised_date=self.today - timedelta(days=15),
                                    owner=self._emp(i)))
        self._get(M.Assumption, company=c, project=self.project,
                  statement="Client provides uninterrupted land access from week 2.",
                  defaults=dict(level='project', validity='pending', status='open'))
        self._get(M.Constraint, company=c, project=self.project,
                  description="No night work permitted within 200m of residential zones.",
                  defaults=dict(level='project', constraint_type='regulatory',
                                severity='high', status='active'))
        self._get(M.PlanningDependency, company=c, project=self.project,
                  description="Utility diversion by DESCO before culvert works.",
                  defaults=dict(level='project', dependency_type='external', status='at_risk',
                                depends_on_ref="DESCO utility diversion permit",
                                owner=self._emp(1),
                                needed_by_date=self.today + timedelta(days=21)))
        self._get(M.LessonLearned, company=c, project=self.project,
                  title="Order long-lead bitumen before monsoon",
                  defaults=dict(source_type='risk', visibility='company',
                                what_happened="Bitumen lead time doubled during monsoon.",
                                recommendation="Place orders one quarter ahead.",
                                tags=['procurement', 'schedule']))

    # ================= Phase 6 — stakeholders =============================
    def seed_stakeholders(self):
        c = self.company
        rows = [("Roads & Highways Dept", 'external', 'client', 'high', 'high', 'manage_closely'),
                ("Local Community Forum", 'external', 'end_user', 'low', 'high', 'keep_informed'),
                ("Environment Regulator", 'external', 'regulator', 'high', 'low', 'keep_satisfied'),
                (None, 'internal', 'sponsor', 'high', 'high', 'manage_closely')]
        for i, (name, kind, role, infl, inter, quad) in enumerate(rows, start=1):
            kw = dict(company=c, project=self.project, level='project')
            defaults = dict(stakeholder_kind=kind, role=role, influence=infl, interest=inter,
                            quadrant=quad, engagement_current='neutral',
                            engagement_desired='supportive', sentiment='neutral')
            if name:
                self._get(M.Stakeholder, external_name=name, **kw, defaults=defaults)
            else:
                self._get(M.Stakeholder, employee=self._emp(1), **kw, defaults=defaults)

        plan = self._get(M.CommunicationPlan, company=c, project=self.project,
                         name=f"{TAG} Communication Plan",
                         defaults=dict(level='project', owner=self._emp(1),
                                       objective="Keep client and community informed weekly."))
        act = self._get(M.CommunicationActivity, plan=plan, title="Monthly progress report",
                        defaults=dict(channel='email', frequency='monthly',
                                      format='report', owner=self._emp(1), status='active',
                                      next_due_date=self.today + timedelta(days=14)))
        act.audience.set(M.Stakeholder.objects.filter(project=self.project)[:2])
        mtg = self._get(M.Meeting, company=c, project=self.project, title="Weekly site coordination",
                        defaults=dict(meeting_type='status', level='project',
                                      scheduled_at=timezone.now() + timedelta(days=3),
                                      duration_min=60,
                                      location="Site office", organizer=self._emp(1),
                                      owner=self._emp(1), status='scheduled'))
        self._get(M.MeetingAttendee, meeting=mtg, employee=self._emp(2),
                  defaults=dict(attendance='invited'))
        self._get(M.MeetingActionItem, meeting=mtg, description="Chase DESCO diversion approval",
                  defaults=dict(owner=self._emp(1), due_date=self.today + timedelta(days=10),
                                status='open'))
        self._get(M.DecisionLog, company=c, project=self.project, decision_ref=f"{TAG}-DEC-001",
                  defaults=dict(title="Switch to night paving on main carriageway",
                                level='project', decision_type='schedule', linked_meeting=mtg,
                                description="Approved for zones outside the 200m residential buffer.",
                                rationale="Recovers 9 days lost to monsoon without breaching the noise constraint.",
                                decided_by=self._emp(1), decision_date=self.today - timedelta(days=5),
                                owner=self._emp(1), status='approved'))

    # ================= Phase 7 — quality ==================================
    def seed_quality(self):
        c = self.company
        std = self._get(M.QualityStandard, company=c, code=f"{TAG}-ASTM",
                        defaults=dict(name="ASTM D6927 Marshall Stability",
                                      standard_body='astm', is_active=True))
        qp = self._get(M.QualityPlan, company=c, project=self.project,
                       title=f"{TAG} Quality Plan",
                       defaults=dict(level='project', status='active', owner=self._emp(1),
                                     objective="Zero critical defects at handover.",
                                     quality_policy="Inspect and test per ASTM/client spec."))
        qp.standards.add(std)

        dct = ContentType.objects.get_for_model(M.Deliverable)
        for d in self.deliverables[:3]:
            self._get(M.AcceptanceCriterion, content_type=dct, object_id=str(d.pk),
                      criterion=f"{d.name}: passes specified compaction and thickness tests.",
                      defaults=dict(method='test', status='pending', mandatory=True,
                                    quality_plan=qp, metric="Compaction",
                                    target_value="95", tolerance="-2"))

        for i, (title, sev, dtype) in enumerate([
            ("Honeycombing on culvert headwall", 'major', 'workmanship'),
            ("Aggregate gradation out of spec", 'minor', 'material'),
            ("Missing pour card for pier 3", 'minor', 'documentation')], start=1):
            self._get(M.Defect, company=c, defect_ref=f"{TAG}-D{i:03d}",
                      defaults=dict(title=title, severity=sev, defect_type=dtype, status='open',
                                    found_in='inspection',
                                    content_type=dct, object_id=str(self.deliverables[0].pk),
                                    reported_by=self._emp(i), assigned_to=self._emp(i + 1),
                                    found_date=self.today - timedelta(days=i * 4),
                                    due_date=self.today + timedelta(days=14),
                                    description=f"{title} — raised during routine inspection."))

        # The materialised read model. Without it the Quality ▸ KPIs tab is empty
        # and the dashboard bundle's whole `quality` section is null, so the
        # project's composite health is computed from five sections, not six.
        self._get(M.QualityKPISnapshot, company=c, project=self.project,
                  as_of_date=self.today,
                  defaults=dict(open_defects=3, critical_defects=0, ncr_count=1,
                                defect_density=Decimal('0.42'),
                                ncr_closure_rate=Decimal('60.00'),
                                capa_closure_rate=Decimal('50.00'),
                                first_pass_yield=Decimal('91.50'),
                                rework_pct=Decimal('4.20'),
                                inspection_pass_rate=Decimal('93.75'),
                                cost_of_nonconformance=Decimal('185000.00')))

    # ================= Phase 10 — construction & WIP ======================
    def seed_construction(self):
        """
        The construction/WIP chain, built on the project's REAL BOQ lines.

        Order matters and mirrors how the money actually moves on a site:
        contract → measured work → IPC to the client → revenue recognised →
        WIP capitalised and relieved, with the subcontract chain (package →
        work order → RA bill) running alongside. Seeding any of it against
        invented BOQ lines would make every measurement unbillable, so the
        project's own BOQ is the spine.
        """
        from project_management.boq_management.models import BOQHeaderLineItem
        from supplier_management.models import Vendor
        from cost_center.models import CostCenter

        c, p = self.company, self.project
        today = self.today
        currency = Currency.objects.filter(company=c, code='BDT').first() or \
            Currency.objects.filter(company=c).first()
        cost_center = (CostCenter.objects.filter(company=c, cost_center_project=p).first()
                       or CostCenter.objects.filter(company=c, is_active=True).first())

        # Biggest items first. Measuring 35% of six site-facility lines came to
        # about 2 lakh against a nine-figure contract, which made every
        # downstream billing and WIP figure look broken rather than merely small.
        boq_lines = list(
            BOQHeaderLineItem.objects.filter(boq_header__project=p)
            .select_related('unit', 'boq_header').order_by('-estimated_cost')[:8]
        )
        if not boq_lines:
            self.stdout.write(self.style.WARNING(
                "  no BOQ lines on this project — construction phase skipped"))
            return
        self.boq_lines = boq_lines

        # ---- contract -------------------------------------------------
        # An item-rate contract IS the priced BOQ, so take the value from the
        # project's own lines rather than inventing one that no other page agrees
        # with. Cost estimates come from the seeded budget for the same reason:
        # the WIP report divides cost incurred by the forecast at completion.
        boq_total = BOQHeaderLineItem.objects.filter(boq_header__project=p).aggregate(
            s=Sum('estimated_cost'))['s'] or Decimal('0')
        contract_value = Decimal(boq_total).quantize(Decimal('0.01'))
        est_cost = Decimal(getattr(self.version, 'total_planned_cost', 0) or 0)
        eac = Decimal('127100000.00')       # matches the seeded RollingForecast
        cost_incurred = Decimal('39400000.00')
        poc = (cost_incurred / eac * 100).quantize(Decimal('0.01')) if eac else Decimal('0')
        self.contract = self._get(
            M.Contract, company=c, contract_no=f"{TAG}-CTR-001",
            defaults=dict(
                project=p, title="Pangaon Road Upgrade — Main Civil Works",
                client_name="Roads & Highways Department", client_ref="RHD/PNG/2026/17",
                contract_type='item_rate', contract_value=contract_value,
                original_value=contract_value, currency=currency, cost_center=cost_center,
                retention_pct=Decimal('10.00'), retention_cap_pct=Decimal('5.00'),
                mobilization_advance_pct=Decimal('10.00'),
                advance_recovery_pct=Decimal('20.00'),
                has_escalation=True,
                escalation_formula={'base': 'PWD-2026-Q1', 'weights': {'bitumen': 0.4, 'cement': 0.3, 'labour': 0.3}},
                defect_liability_days=365,
                start_date=today - timedelta(days=60),
                completion_date=today + timedelta(days=240),
                status='active', approved_at=timezone.now(), approved_by=self._emp(1),
                created_by=self.emp))

        for i, ms in enumerate(M.Milestone.objects.filter(schedule__project=p).order_by('target_date')):
            self._get(M.ContractMilestone, contract=self.contract, name=ms.name,
                      defaults=dict(milestone=ms,
                                    milestone_value=contract_value * Decimal('0.25'),
                                    trigger='physical_pct',
                                    target_pct=Decimal(str(25 * (i + 1))),
                                    target_date=ms.target_date,
                                    status='achieved' if ms.status == 'achieved' else 'pending'))

        # ---- variation order ------------------------------------------
        vo = self._get(
            M.VariationOrder, company=c, contract=self.contract, vo_no=f"{TAG}-VO-001",
            defaults=dict(
                project=p, title="Additional drainage at chainage 4+200",
                description="Client instructed an extra 180 m of RCC box drain.",
                justification="Unforeseen ground water encountered during excavation.",
                vo_type='addition', contract_value_impact=Decimal('4850000.00'),
                time_impact_days=14, status='approved',
                revised_contract_value=contract_value + Decimal('4850000.00'),
                requested_by=self._emp(2), decided_at=timezone.now(),
                decided_by=self._emp(1), created_by=self.emp))
        self._get(M.VariationOrderLine, variation_order=vo, boq_line=boq_lines[1],
                  defaults=dict(action='add', quantity=Decimal('180.000'),
                                rate=Decimal('26944.444'), amount=Decimal('4850000.00'),
                                applied=True))

        # ---- mobilisation advance -------------------------------------
        advance_amount = (contract_value * Decimal('0.10')).quantize(Decimal('0.01'))
        advance = self._get(
            M.AdvancePayment, contract=self.contract, advance_type='mobilization',
            defaults=dict(advance_amount=advance_amount,
                          paid_date=today - timedelta(days=55),
                          recovery_pct=Decimal('20.00'),
                          balance=(advance_amount * Decimal('0.76')).quantize(Decimal('0.01')),
                          status='partially_recovered', created_by=self.emp))

        # ---- measured work against the real BOQ -----------------------
        self.measurements = []
        # Bill a little behind the physical progress, so the project reads as
        # underbilled — which is the position the WIP report exists to flag.
        billable = sum((Decimal(l.quantity) * Decimal(l.rate) for l in boq_lines[:4]), Decimal('0'))
        target_gross = (contract_value * poc / 100 * Decimal('0.87')).quantize(Decimal('0.01'))
        measured_fraction = min(Decimal('0.9'), (target_gross / billable) if billable else Decimal('0'))

        for i, line in enumerate(boq_lines[:4], start=1):
            qty = (Decimal(line.quantity) * measured_fraction).quantize(Decimal('0.001'))
            rate = Decimal(line.rate)
            m = self._get(
                M.WorkMeasurement, company=c, project=p, measurement_no=f"{TAG}-WM-{i:03d}",
                defaults=dict(
                    boq_line=line,
                    schedule_task=self.tasks[min(i, len(self.tasks) - 1)] if getattr(self, 'tasks', None) else None,
                    location_ref=f"Ch {i}+{i * 200:03d}",
                    period_from=today - timedelta(days=30), period_to=today - timedelta(days=1),
                    previous_cum_qty=Decimal('0.000'), current_qty=qty, cumulative_qty=qty,
                    rate_snapshot=rate, measured_value=(qty * rate).quantize(Decimal('0.01')),
                    is_joint_measurement=True, measured_by=self._emp(3),
                    verified_by=self._emp(1), verified_at=timezone.now(),
                    status='billed', created_by=self.emp))
            self.measurements.append(m)

        gross = sum((m.measured_value for m in self.measurements), Decimal('0'))

        # ---- interim payment certificates -----------------------------
        retention = (gross * Decimal('0.10')).quantize(Decimal('0.01'))
        adv_rec = (gross * Decimal('0.20')).quantize(Decimal('0.01'))
        escalation = (gross * Decimal('0.018')).quantize(Decimal('0.01'))
        tax = (gross * Decimal('0.05')).quantize(Decimal('0.01'))
        vat = (gross * Decimal('0.075')).quantize(Decimal('0.01'))
        ipc1 = self._get(
            M.InterimPaymentCertificate, company=c, contract=self.contract, ipc_no=f"{TAG}-IPC-001",
            defaults=dict(
                period_from=today - timedelta(days=60), period_to=today - timedelta(days=31),
                gross_work_value=gross, escalation_amount=escalation,
                retention_amount=retention, advance_recovery_amount=adv_rec,
                tax_amount=tax, vat_amount=vat, previous_cum_value=Decimal('0.00'),
                net_certified_amount=gross + escalation - retention - adv_rec - tax,
                status='certified', certified_by=self._emp(1), certified_at=timezone.now(),
                created_by=self.emp))
        self._get(
            M.InterimPaymentCertificate, company=c, contract=self.contract, ipc_no=f"{TAG}-IPC-002",
            defaults=dict(
                period_from=today - timedelta(days=30), period_to=today,
                gross_work_value=(gross * Decimal('0.6')).quantize(Decimal('0.01')),
                escalation_amount=Decimal('0.00'),
                retention_amount=(gross * Decimal('0.06')).quantize(Decimal('0.01')),
                advance_recovery_amount=(gross * Decimal('0.12')).quantize(Decimal('0.01')),
                tax_amount=Decimal('0.00'), vat_amount=Decimal('0.00'),
                previous_cum_value=gross,
                net_certified_amount=(gross * Decimal('0.42')).quantize(Decimal('0.01')),
                status='submitted', created_by=self.emp))

        for m in self.measurements:
            self._get(M.BillingMeasurement, work_measurement=m, ipc=ipc1,
                      defaults=dict(billed_qty=m.current_qty, billed_value=m.measured_value))

        self._get(M.RetentionLedger, contract=self.contract, bill_type='ipc',
                  bill_ref=ipc1.ipc_no,
                  defaults=dict(held_amount=retention, released_amount=Decimal('0.00'),
                                balance=retention, release_trigger='dlp_expiry'))
        self._get(M.AdvanceRecoverySchedule, advance=advance, bill_type='ipc',
                  bill_ref=ipc1.ipc_no,
                  defaults=dict(recovery_amount=adv_rec, recovered_at=today - timedelta(days=20)))
        self._get(M.PriceEscalation, contract=self.contract,
                  period_from=today - timedelta(days=60), period_to=today - timedelta(days=31),
                  defaults=dict(base_indices={'bitumen': 100, 'cement': 100, 'labour': 100},
                                current_indices={'bitumen': 108, 'cement': 103, 'labour': 105},
                                escalation_factor=Decimal('1.0180'),
                                applicable_value=gross, escalation_amount=escalation,
                                applied_to_ipc=ipc1, computed_by=self._emp(2)))

        # ---- revenue recognition (cost-to-cost) ------------------------
        recognised = (contract_value * poc / 100).quantize(Decimal('0.01'))
        self._get(
            M.RevenueRecognitionRun, company=c, contract=self.contract, run_no=f"{TAG}-RR-001",
            defaults=dict(
                project=p, method='cost_to_cost', as_of_date=today,
                period_label=today.strftime('%B %Y'), percent_complete=poc,
                contract_value_snapshot=contract_value,
                estimated_cost_snapshot=est_cost or eac,
                cost_incurred_to_date=cost_incurred,
                recognised_revenue_to_date=recognised, recognised_cost_to_date=cost_incurred,
                period_revenue=recognised, period_cost=cost_incurred,
                billed_to_date=gross,
                # Positive = earned but not yet billed, which is what a POC run
                # exists to surface.
                unbilled_amount=max(recognised - gross, Decimal('0.00')),
                deferred_amount=max(gross - recognised, Decimal('0.00')),
                status='posted', created_by=self.emp, posted_at=timezone.now()))

        # ---- subcontract chain ----------------------------------------
        vendor = Vendor.objects.filter(company=c, is_active=True).order_by('vendor_code').first()
        package = self._get(
            M.SubcontractPackage, company=c, project=p, package_no=f"{TAG}-PKG-001",
            defaults=dict(execution_mode='subcontract', subcontractor=vendor,
                          title="Earthworks & subgrade subcontract",
                          package_value=(contract_value * Decimal('0.16')).quantize(Decimal('0.01')),
                          currency=currency,
                          retention_pct=Decimal('10.00'), advance_pct=Decimal('10.00'),
                          advance_recovery_pct=Decimal('20.00'), is_back_to_back=True,
                          status='active', awarded_at=timezone.now(), created_by=self.emp))
        for line in boq_lines[:3]:
            sub_rate = (Decimal(line.rate) * Decimal('0.88')).quantize(Decimal('0.001'))
            self._get(M.SubcontractBOQLine, package=package, boq_line=line,
                      defaults=dict(description=line.description[:200],
                                    quantity=Decimal(line.quantity), sub_rate=sub_rate,
                                    client_rate=Decimal(line.rate),
                                    amount=(Decimal(line.quantity) * sub_rate).quantize(Decimal('0.01')),
                                    unit=line.unit))

        work_order = self._get(
            M.WorkOrder, company=c, project=p, wo_no=f"{TAG}-WO-001",
            defaults=dict(package=package, issued_to_type='subcontractor', subcontractor=vendor,
                          scope_description="Cut, fill and subgrade preparation, Ch 0+000 to 3+500.",
                          schedule_task=self.tasks[3] if getattr(self, 'tasks', None) and len(self.tasks) > 3 else None,
                          start_date=today - timedelta(days=40),
                          due_date=today + timedelta(days=50),
                          value=(contract_value * Decimal('0.16')).quantize(Decimal('0.01')),
                          status='in_progress',
                          issued_by=self._emp(1), created_by=self.emp))
        self._get(M.MaterialIssueToSubcontractor, company=c, package=package,
                  material_issue_ref=f"{TAG}-MI-001",
                  defaults=dict(work_order=work_order, subcontractor=vendor,
                                item_ref="Diesel (HSD)", issued_qty=Decimal('4800.000'),
                                issue_value=Decimal('528000.00'),
                                recovered_value=Decimal('264000.00'),
                                issue_date=today - timedelta(days=25)))

        ra_gross = (contract_value * Decimal('0.052')).quantize(Decimal('0.01'))
        self._get(
            M.SubcontractorRABill, company=c, package=package, ra_no=f"{TAG}-RA-001",
            defaults=dict(
                work_order=work_order, subcontractor=vendor,
                period_from=today - timedelta(days=40), period_to=today - timedelta(days=11),
                previous_cum_value=Decimal('0.00'), gross_work_value=ra_gross,
                material_recovery_amount=Decimal('264000.00'),
                retention_amount=(ra_gross * Decimal('0.10')).quantize(Decimal('0.01')),
                advance_recovery_amount=(ra_gross * Decimal('0.20')).quantize(Decimal('0.01')),
                escalation_amount=Decimal('0.00'),
                ait_amount=(ra_gross * Decimal('0.05')).quantize(Decimal('0.01')),
                vat_amount=Decimal('0.00'),
                net_payable_amount=(ra_gross * Decimal('0.65')).quantize(Decimal('0.01')) - Decimal('264000.00'),
                status='certified', certified_by=self._emp(1), certified_at=timezone.now(),
                created_by=self.emp))

        # ---- site execution -------------------------------------------
        for d in range(1, 4):
            report_date = today - timedelta(days=d)
            dpr = self._get(
                M.DailyProgressReport, company=c, project=p, report_date=report_date,
                defaults=dict(location_ref="Ch 0+000 — 3+500",
                              weather='rain' if d == 2 else 'clear',
                              weather_lost_hours=Decimal('3.50') if d == 2 else Decimal('0.00'),
                              summary="Earthworks continued; subgrade compaction on the north stretch.",
                              issues="Water logging at Ch 1+400 after overnight rain." if d == 2 else "",
                              status='approved', prepared_by=self._emp(3)))
            self._get(M.DPRLine, dpr=dpr, line_type='labour', trade_resource_ref="Earthworks gang",
                      defaults=dict(headcount=24, hours=Decimal('8.00')))
            self._get(M.DPRLine, dpr=dpr, line_type='work_done', boq_line=boq_lines[1],
                      defaults=dict(quantity_done=Decimal('180.000'),
                                    remarks="Cut to spoil, hauled to embankment."))

        for d in range(1, 6):
            for res in [r for r in getattr(self, 'resources', []) if r.resource_type == 'machine'][:2]:
                self._get(M.EquipmentLog, company=c, project=p, resource=res,
                          log_date=today - timedelta(days=d),
                          defaults=dict(working_hours=Decimal('7.50'), idle_hours=Decimal('1.00'),
                                        breakdown_hours=Decimal('0.50') if d == 3 else Decimal('0.00'),
                                        fuel_qty=Decimal('62.000'), fuel_cost=Decimal('6820.00'),
                                        hire_cost=Decimal('18500.00'),
                                        operator_ref="Operator A", location_ref="Ch 1+200"))

        for item, theo, issued, consumed, output in [
            ("Bitumen 60/70", Decimal('420.000'), Decimal('448.000'), Decimal('441.000'), Decimal('418.000')),
            ("Cement OPC", Decimal('1850.000'), Decimal('1920.000'), Decimal('1902.000'), Decimal('1840.000')),
        ]:
            wastage = issued - consumed
            self._get(M.MaterialReconciliation, company=c, project=p, item_ref=item,
                      period_from=today - timedelta(days=30), period_to=today,
                      defaults=dict(boq_line=boq_lines[0], theoretical_qty=theo,
                                    issued_qty=issued, consumed_qty=consumed,
                                    measured_output_qty=output, wastage_qty=wastage,
                                    wastage_pct=(wastage / issued * 100).quantize(Decimal('0.01')),
                                    wastage_value=(wastage * Decimal('8400')).quantize(Decimal('0.01')),
                                    reconciled_by=self._emp(2)))

        for crew, out, line in [("1 excavator + 2 tippers + 4 helpers", Decimal('420.000'), boq_lines[1]),
                                ("Paver + roller train + 8 helpers", Decimal('185.000'), boq_lines[2])]:
            self._get(M.ProductivityNorm, company=c, boq_line=line, crew_definition=crew,
                      defaults=dict(expected_output_per_day=out, unit=line.unit, is_active=True))

        # ---- WIP ------------------------------------------------------
        capitalised = cost_incurred
        relieved = (cost_incurred * Decimal('0.72')).quantize(Decimal('0.01'))
        self._get(M.WIPEntry, company=c, project=p, direction='CAPITALIZE',
                  entry_date=today - timedelta(days=30),
                  defaults=dict(cost_center=cost_center, amount_base=capitalised,
                                status='CAPITALIZED', created_by=self.emp))
        relief = self._get(
            M.WIPReliefDocument, company=c, project=p, relief_no=f"{TAG}-WIPR-001",
            defaults=dict(contract=self.contract, trigger='poc', relief_date=today,
                          narration="WIP relieved against the posted percentage-of-completion run.",
                          total_amount_base=relieved, status='approved',
                          created_by=self.emp, approved_at=timezone.now()))
        self._get(M.WIPReliefLine, document=relief, cost_center=cost_center,
                  defaults=dict(amount_base=relieved))
        self._get(M.WIPEntry, company=c, project=p, direction='RELIEVE',
                  entry_date=today,
                  defaults=dict(cost_center=cost_center, amount_base=relieved,
                                status='RELIEVED', created_by=self.emp))
        # Its own row: material issues add more for the same cost center, one per budget line.
        self._get(M.WIPBalance, company=c, project=p, cost_center=cost_center, item_category=None,
                  boq_budgeting_line=None, defaults=dict(capitalized_base=capitalised, relieved_base=relieved))

    # ================= Phase 8/9 — dashboard + reports ====================
    def seed_dashboard(self):
        c = self.company
        for metric, green, amber in [("spi", Decimal('0.95'), Decimal('0.85')),
                                     ("cpi", Decimal('0.95'), Decimal('0.85'))]:
            self._get(M.KPIThresholdConfig, company=c, metric_code=metric,
                      defaults=dict(green_max=green, amber_max=amber,
                                    direction='higher_better', applies_to='project',
                                    is_default=True, created_by=self.emp))
        # Build the snapshots with the real assembler rather than hand-writing a
        # payload: a faked flat dict does not match the sectioned bundle the
        # cockpit reads, so every rolled-up metric would render as null.
        from project_management.planning_and_forecasting.dashboard_feature.utils import DashboardUtils
        utils = DashboardUtils(None)
        utils.assemble_project(self.project, as_of=self.today, source='seed')
        utils.assemble_program(self.program, as_of=self.today, source='seed')
        utils.assemble_portfolio(self.portfolio, as_of=self.today, source='seed')
        self.counts['DashboardKPISnapshot'] = self.counts.get('DashboardKPISnapshot', 0) + 3
