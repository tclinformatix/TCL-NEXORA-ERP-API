# utils/metadata.py
from django.db.models import Q
from django.core.exceptions import ValidationError
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot,LocationModelSnapshot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

class MetadataBuilder:
    """
    Builds the response of a module's ``utils`` endpoint.

    Contract (shared with HRM-API's builder and the frontend dropdown hooks):
      * ``?static=true``      -> choices and the user's ``companies``.
      * ``?<key>=true``       -> ``{"<key>": {"count", "next", "results"}}``, paged
                                 with ``<key>_page`` and searched with ``<key>_search``
                                 (some older helpers keep a bespoke search param).
    """

    def __init__(self, request, user_locations=None):
        self.request = request
        self.company_id = None
        self.project_code = None
        if user_locations is None:
            self.user_location,self.user_locations = UserAccessServiceUtils(self.request).get_user_location()
        else:
            self.user_location, self.user_locations = None, user_locations
        self.data = {}

    # ── generic ───────────────────────────────────────────────────────────────

    def param(self, name, default=None):
        return self.request.query_params.get(name, default)

    def wants(self, flag):
        """True when the caller asked for ``flag`` (``?<flag>=true``)."""
        return str(self.request.query_params.get(flag, "")).lower() == "true"

    def add_value(self, key, value):
        """A non-paginated payload (document lines, computed figures, ids)."""
        self.data[key] = value

    def add_companies(self, companies, key="companies"):
        from snapshot.serializers import CompanyModelSnapshotListSerializer
        self.add_serializer(key, companies, CompanyModelSnapshotListSerializer)

    def _page_number(self, key):
        try:
            page = int(self.request.query_params.get(f"{key}_page", 1))
        except (TypeError, ValueError):
            page = 1
        return max(page, 1)

    def _next_url(self, key, page):
        params = self.request.query_params.copy()
        params[f"{key}_page"] = page + 1
        return f"{self.request.build_absolute_uri(self.request.path)}?{params.urlencode()}"

    def search_for(self, key, legacy=None):
        """
        The search text for ``key``: ``<key>_search``, else the endpoint's older
        bespoke param (``legacy``) so callers still sending that keep working.
        """
        search = self.request.query_params.get(f"{key}_search")
        if search is None and legacy:
            search = self.request.query_params.get(legacy)
        return search

    def add_rows(self, key, rows, search_fields=None, search_param=None, limit=20):
        """
        Same envelope and paging as ``add_queryset`` for a list computed in Python
        (rows that can't be expressed as one queryset, e.g. per-item stock figures).
        """
        rows = list(rows)
        search = self.search_for(key, search_param)
        if search and search_fields:
            words = search.lower().split()
            rows = [
                r for r in rows
                if all(any(w in str(r.get(f) or "").lower() for f in search_fields) for w in words)
            ]
        page = self._page_number(key)
        offset = (page - 1) * limit
        self.data[key] = {
            "count": len(rows),
            "next": self._next_url(key, page) if offset + limit < len(rows) else None,
            "results": rows[offset:offset + limit],
        }

    @staticmethod
    def _apply_search(queryset, search, search_fields):
        """Every word of ``search`` must match one of ``search_fields`` (icontains)."""
        if not (search and search_fields):
            return queryset
        combined = Q()
        for word in search.split():
            word_q = Q()
            for field in search_fields:
                word_q |= Q(**{f"{field}__icontains": word})
            combined &= word_q
        return queryset.filter(combined)

    def add_page(self, key, queryset, to_rows, search_fields=None, search_param=None, limit=20):
        """
        Paginated block like ``add_queryset``, but each page is shaped by ``to_rows``
        (e.g. ``lambda objs: SomeSerializer(objs, many=True).data``) so an endpoint can
        page through rows without changing the shape it always returned.
        """
        queryset = self._apply_search(queryset, self.search_for(key, search_param), search_fields)
        page = self._page_number(key)
        count = queryset.count()
        offset = (page - 1) * limit
        self.data[key] = {
            "count": count,
            "next": self._next_url(key, page) if offset + limit < count else None,
            "results": list(to_rows(list(queryset[offset:offset + limit]))),
        }

    def add_list(self, key, queryset, values, search_fields=None, search_param=None, limit=20):
        """Paginated ``add_queryset`` whose search param defaults to ``<key>_search``."""
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=values,
            search=self.search_for(key, search_param),
            search_fields=search_fields,
            limit=limit,
        )

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def add_choices(self, key, choices):
        self.data[key] = dict(choices)

    def add_serializer(self, key, queryset, serializer):
        self.data[key] = serializer(queryset, many=True).data

    def add_queryset(
        self,
        key,
        queryset,
        values,
        search=None,
        search_fields=None,
        limit=20,
    ):
        queryset = self._apply_search(queryset, search, search_fields)

        page_param = f"{key}_page"
        try:
            page = int(self.request.query_params.get(page_param, 1))
        except (TypeError, ValueError):
            page = 1
        page = max(page, 1)

        count = queryset.count()
        offset = (page - 1) * limit
        results = list(queryset.values(*values)[offset:offset + limit])

        next_url = None
        if offset + limit < count:
            params = self.request.query_params.copy()
            params[page_param] = page + 1
            next_url = f"{self.request.build_absolute_uri(self.request.path)}?{params.urlencode()}"

        self.data[key] = {
            "count": count,
            "next": next_url,
            "results": results,
        }

    def require_company(self):
        # ``company_id`` wins; otherwise the company already resolved for this
        # request (``require_project_company``), so shared helpers work for both.
        self.company_id = self.request.query_params.get("company_id") or self.company_id
        if not self.company_id:
            raise ValidationError("Company ID is required.")
        return self.company_id

    def require_accessible_company(self):
        """``require_company``, refusing (403) a company the caller may not act in."""
        from rest_framework.exceptions import PermissionDenied
        from system_manager.utils.company_scope import company_accessible
        company_id = self.require_company()
        if not company_accessible(self.request, company_id):
            raise PermissionDenied("You do not have access to this company.")
        return company_id

    def require_project(self):
        self.project_code = self.request.query_params.get("project_code")
        if not self.project_code:
            raise ValidationError("Project Code is required.")
        return self.project_code

    def require_project_company(self, param="project"):
        """
        The company a list is scoped to, for pages that pass the project instead of
        ``company_id`` (most planning screens send ``?project=<code>``). The project
        must sit in one of the user's locations; ``company_id`` is the fallback.
        """
        from project_management.models import Project
        project_code = self.request.query_params.get(param)
        if not project_code:
            return self.require_company()
        project = (Project.objects.select_related("project_type")
                   .filter(project_code=project_code, project_location__in=self.user_locations)
                   .first())
        if project is None:
            raise ValidationError("Project not found.")
        self.project_code = project_code
        self.company_id = str(project.project_type.company_id)
        return self.company_id

    def required_param(self, name, label=None):
        """A parent id a dependent list can't be built without (400 when absent)."""
        value = self.request.query_params.get(name)
        if not value:
            raise ValidationError(f"{label or name} is required.")
        return value

    def add_departments(self, key="departments"):
        """Distinct departments of the company's employees, from the HRM snapshot."""
        self.require_company()
        company = CompanyModelSnapShot.objects.get(pk=self.company_id)
        queryset = (EmployeeModelSnapshot.objects
                    .filter(company_reference_id=company.reference_id)
                    .values("employee_department_id", "employee_department_name")
                    .distinct()
                    .order_by("employee_department_name", "employee_department_id"))
        self.add_list(
            key=key,
            queryset=queryset,
            values=["employee_department_id", "employee_department_name"],
            search_fields=["employee_department_name"],
        )

    def add_posting_accounts(self, key="accounts", extra_values=None, postable_only=False, account_type=None,
                             include_headers=False):
        """
        The company's accounts for a posting picker: a single chart keeps only the
        company-wide accounts (``coa_entity_type=''``). With no accounting
        configuration the page holds one placeholder row, as these screens always showed.

        ``postable_only`` leaves out header and inactive accounts, which no entry may
        use (``include_headers`` keeps the active headers, for picking a parent account);
        ``account_type`` keeps a single type (e.g. ``ASSET``).
        """
        from accounting.models import Account, CompanyAccountingConfig
        self.require_company()
        config = CompanyAccountingConfig.objects.filter(company__id=self.company_id).first()
        values = ["id", "code", "name", *(extra_values or [])]
        if config is None:
            placeholder = {"id": "-1", "code": "N/A", "name": "No Accounting Configuration Set"}
            placeholder.update({field: "" for field in (extra_values or [])})
            self.add_rows(key, [placeholder])
            return
        queryset = Account.objects.filter(company__id=self.company_id)
        if config.coa_type == "SINGLE":
            queryset = queryset.filter(coa_entity_type="")
        if postable_only:
            queryset = queryset.filter(is_active=True)
            if not include_headers:
                queryset = queryset.filter(is_header=False)
        if account_type:
            queryset = queryset.filter(account_type=account_type)
        self.add_list(key=key, queryset=queryset.order_by("code"), values=values,
                      search_fields=["code", "name"])

    def add_bank_accounts_with_bank(self, key="bank_accounts"):
        """Bank accounts of the company's banks, each carrying its bank's name."""
        from accounting.bank_management.models import BankAccount
        from django.db.models import F
        self.require_company()
        self.add_list(
            key=key,
            queryset=(BankAccount.objects.filter(bank__company__id=self.company_id)
                      .annotate(bank_name=F("bank__name"))
                      .order_by("-created_at")),
            values=["id", "branch_name", "account_name", "account_number", "bank_name"],
            search_fields=["account_name", "account_number", "branch_name", "bank__name"],
        )

    def add_currency(self,key="currency"):
        from accounting.models import Currency
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Currency.objects.filter(company__id=self.company_id),
            values=["id","code","symbol","name"],
            search=self.request.query_params.get("currency_search") or self.request.query_params.get("currenct_search"),
            search_fields=["code","symbol","name"],
            limit=20
        )

    def add_currencies(self, key="currencies"):
        """The company's currencies, searched with ``<key>_search``."""
        from accounting.models import Currency
        self.add_list(key, Currency.objects.filter(company__id=self.require_company()).order_by("code", "id"),
                      ["id", "code", "name", "symbol"], ["code", "name", "symbol"])

    def add_active_cost_centers(self, key="cost_centers"):
        """The company's active cost centers, whatever their location, searched with ``<key>_search``."""
        from cost_center.models import CostCenter
        company_id = self.require_company()
        # ``company`` is nullable on a center; its type always carries one.
        self.add_list(key, CostCenter.objects.filter(Q(company__id=company_id)
                                                     | Q(company__isnull=True, cost_center_type__company__id=company_id),
                                                     is_active=True).order_by("cost_center_name", "id"),
                      ["id", "cost_center_name", "short_name"], ["cost_center_name", "short_name"])

    def add_subsidiary_entities(self, key="subsidiary_entities"):
        """The company's active sub-ledger entities, searched with ``<key>_search``."""
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        self.add_list(key, SubsidiaryEntity.objects.filter(company__id=self.require_company(), is_active=True)
                      .order_by("code", "id"),
                      ["id", "code", "display_name", "entity_type"], ["code", "display_name"])

    def add_cost_center(self,key="cost_center",location_scoped=True,project_code=None):
        from cost_center.models import CostCenter
        self.require_company()
        queryset = CostCenter.objects.filter(company__id=self.company_id)
        if location_scoped:
            queryset = queryset.filter(cost_center_project__project_location__in=self.user_locations)
        project_code = project_code or self.request.query_params.get("cost_center_project_code")
        if project_code:
            queryset = queryset.filter(cost_center_project__project_code=project_code)
        self.add_queryset(
            key=key,
            queryset=queryset.distinct().order_by("cost_center_name"),
            values=["id","cost_center_name"],
            search=self.request.query_params.get("cost_center_search"),
            search_fields=["cost_center_name"],
            limit=20
        )

    def add_employees(self, key="employees", location_scoped=True, active_only=True):
        self.require_company()
        company = CompanyModelSnapShot.objects.get(pk=self.company_id)
        queryset = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
        if active_only:
            queryset = queryset.filter(employee_status='Active')
        if location_scoped:
            queryset = queryset.filter(working_location_id__in=self.fetch_user_location_ids())
        self.add_queryset(
            key=key,
            queryset=queryset.order_by("employee_full_name"),
            values=["employee_id", "employee_full_name"],
            search=self.search_for(key, "employee_search"),
            search_fields=["employee_id", "employee_full_name"],
            limit=20,
        )

    def add_employees_location_specific(self, key="employees"):
        location_id = self.request.query_params.get("location_id")
        if not location_id:
            raise ValidationError("Location ID is required")
        location = LocationModelSnapshot.objects.get(id=location_id)
        self.add_queryset(
            key=key,
            queryset=EmployeeModelSnapshot.objects.filter(working_location_id=location.reference_id),
            values=["employee_id", "employee_full_name"],
            search=self.request.query_params.get("employee_search"),
            search_fields=["employee_id", "employee_full_name"],
            limit=20,
        )

    def add_portfolios(self, key="portfolios"):
        from project_management.planning_and_forecasting.models import Portfolio
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Portfolio.objects.filter(company__id=self.company_id),
            values=["id", "name", "code"],
            search=self.request.query_params.get("portfolio_search"),
            search_fields=["name", "code"],
            limit=20,
        )

    def add_project_types(self,key="project_types"):
        from project_management.models import ProjectType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=ProjectType.objects.filter(company__id=self.company_id).order_by('type_name'),
            values=["id","type_name"],
            search=self.request.query_params.get("project_types_search"),
            search_fields=['type_name'],
            limit=20
        )

    def add_location(self,key="location",user_locations_only=False):
        from snapshot.models import LocationModelSnapshot
        self.require_company()
        company = CompanyModelSnapShot.objects.get(id=self.company_id)
        queryset = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id)
        if user_locations_only:
            queryset = queryset.filter(pk__in=[location.pk for location in self.user_locations])
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","location_name"],
            search=self.request.query_params.get("location_search"),
            search_fields=["id","location_name"],
            limit=20
        )

    def add_projects(self, key="projects"):
        from project_management.models import Project
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Project.objects.filter(project_type__company__id=self.company_id,
                                            project_location__in=self.user_locations).order_by('project_name','-created_at'),
            values=["project_code", "project_name"],
            search=self.request.query_params.get("project_search"),
            search_fields=["project_code", "project_name"],
            limit=20,
        )

    def add_boq_header(self,key='boq_header'):
        from project_management.boq_management.models import BOQHeader
        self.require_project()
        self.add_queryset(
            key=key,
            queryset = BOQHeader.objects.filter(project__project_code=self.project_code,
                                                project__project_location__in=self.user_locations).order_by('-created_at'),
            values=["pk","title","code"],
            search=self.request.query_params.get("boq_header_search"),
            search_fields=["title","code"],
            limit = 20
        )

    def add_boq_lines(self,key="boq_line"):
        from project_management.boq_management.models import BOQHeaderLineItem
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=BOQHeaderLineItem.objects.filter(boq_header__project__project_code=self.project_code),
            values=["id","code","item_name"],
            search=self.request.query_params.get("boq_line_search"),
            search_fields=["code","item_name"],
            limit=20
        )

    def add_item(self,key="items",queryset=None,extra_values=None):
        from inventory_management.models import Item
        self.require_company()
        if queryset is None:
            queryset = Item.objects.filter(company__id=self.company_id)
        sub_category_id = self.request.query_params.get("sub_category_id")
        if sub_category_id:
            queryset = queryset.filter(sub_category__id=sub_category_id)
        self.add_queryset(
            key=key,
            queryset=queryset.order_by("name"),
            values=["id","sku","name",*(extra_values or [])],
            search=self.request.query_params.get("item_search"),
            search_fields=["sku","name"],
            limit=20
        )

    def add_project_works(self,key="project_works"):
        from project_management.models import ProjectWorks
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=ProjectWorks.objects.filter(project__project_code=self.project_code,
                                                 project__project_location__in=self.user_locations),
            values=["project_work_id","project_work_name"],
            search=self.request.query_params.get("project_work_search"),
            search_fields=["project_work_id","project_work_name"],
            limit=20
        )

    def add_work_breakdown(self,key="work_breakdown"):
        from project_management.models import WorkBreakdown
        self.require_project()
        queryset = WorkBreakdown.objects.filter(work_type__project__project_code=self.project_code,
                                                work_type__project__project_location__in=self.user_locations)
        work_type_id = self.request.query_params.get("work_type_id")
        if work_type_id:
            queryset = queryset.filter(work_type__id=work_type_id)
        self.add_queryset(
            key=key,
            queryset=queryset.order_by("work_type__work_type", "name"),
            # The work type rides along so a caller showing one flat list (Nexora
            # AI's BOQ line card) can say which work type each breakdown is
            # under, without a second call per breakdown.
            values=["id","code","name","work_type_id","work_type__work_type"],
            search=self.request.query_params.get("work_breakdown_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_work_breakdown_hierarchy(self,key="work_breakdown"):
        from project_management.models import WorkBreakdown
        self.require_project()
        queryset = WorkBreakdown.objects.filter(
            work_type__project__project_code=self.project_code,
            work_type__project__project_location__in=self.user_locations
        )
        work_type_id = self.request.query_params.get("work_type_id")
        if work_type_id:
            queryset = queryset.filter(work_type_id=work_type_id)
        parent_id = self.request.query_params.get("parent_id")
        if parent_id:
            queryset = queryset.filter(parent_id=parent_id)
        else:
            queryset = queryset.filter(parent__isnull=True)
        search = self.request.query_params.get("work_breakdown_hierarchy_search")
        if search:
            queryset = queryset.filter(
                Q(code__icontains=search) |
                Q(name__icontains=search)
            )
        queryset = queryset.order_by("name")
        self.data[key] = [
            {
                "id": wb.id,
                "code": wb.code,
                "name": wb.name,
                "parent_id": wb.parent_id,
                "has_children": WorkBreakdown.objects.filter(parent_id=wb.id).exists(),
            }
            for wb in queryset
        ]

    def add_work_type(self,key="work_type"):
        from project_management.models import WorkType
        self.require_company()
        queryset = WorkType.objects.filter(company__id=self.company_id,
                                           project__project_location__in=self.user_locations)
        project_code = self.request.query_params.get("project_code")
        if project_code:
            queryset = queryset.filter(project__project_code=project_code)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","work_type"],
            search=self.request.query_params.get("work_type_search"),
            search_fields=["work_type"],
            limit=20
        )

    def add_unit_of_measure(self,key="uom"):
        from inventory_management.models import UnitOfMeasure
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=UnitOfMeasure.objects.filter(company__id=self.company_id).order_by("name"),
            values=["id","symbol","name"],
            search=self.request.query_params.get("uom_search"),
            search_fields=["symbol","name"],
            limit=20
        )
    
    def add_measurement(self,key="measurement"):
        from project_management.planning_and_forecasting.models import WorkMeasurement,Contract
        self.require_company()
        contract_id = self.request.query_params.get("contract_id")
        queryset = WorkMeasurement.objects.filter(company__id=self.company_id)
        if contract_id:
            project= Contract.objects.get(id=contract_id).project
            queryset = queryset.filter(project=project)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","measurement_no","measured_value"],
            search=self.request.query_params.get("measurement_search"),
            search_fields=["measurement_no"],
            limit=20
        )

    def add_project_categories(self,key="project_categories"):
        from project_management.planning_and_forecasting.models.definition import ProjectCategory
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=ProjectCategory.objects.filter(company__id=self.company_id),
            values=["id","name","code"],
            search=self.request.query_params.get("category_search"),
            search_fields=["name","code"],
            limit=20,
        )

    def add_planning_template(self,key="planning_template"):
        from project_management.planning_and_forecasting.models.definition import PlanningTemplate
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=PlanningTemplate.objects.filter(company__id=self.company_id),
            values=["id","name"],
            search=self.request.query_params.get("planning_template_search"),
            search_fields=["name"],
            limit=20
        )

    def add_schedule(self,key="schedule"):
        from project_management.planning_and_forecasting.models import ProjectSchedule
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=ProjectSchedule.objects.filter(project__project_code=self.project_code),
            values=["id","title"],
            search = self.request.query_params.get("schedule_search"),
            search_fields=["title"],
            limit=20
        )

    def add_schedule_task(self,key="schedule_task"):
        from project_management.planning_and_forecasting.models import ScheduleTask
        schedule_id = self.request.query_params.get("schedule_id")
        if not schedule_id:
            raise ValidationError("Schedule ID is required")
        self.add_queryset(
            key=key,
            queryset=ScheduleTask.objects.filter(schedule__id=schedule_id),
            values=["id","task_name","wbs_code"],
            search=self.request.query_params.get("schedule_task_search"),
            search_fields=["task_name","wbs_code"],
            limit=20
        )

    def add_work_order(self,key="work_order"):
        from project_management.planning_and_forecasting.models import WorkOrder
        self.require_project()
        queryset = WorkOrder.objects.filter(project__project_code=self.project_code)
        subcontractor_package_id = self.request.query_params.get("subcontractor_package_id")
        if subcontractor_package_id:
            queryset = queryset.filter(package__id=subcontractor_package_id)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","wo_no"],
            search=self.request.query_params.get("work_order_search"),
            search_fields=["wo_no"],
            limit=20
        )


    def add_planning_template_item(self,key="planning_template_item"):
        from project_management.planning_and_forecasting.models.definition import PlanningTemplateItem
        planning_template_id = self.request.query_params.get("planning_template_id")
        if not planning_template_id:
            raise ValidationError("Planning Template ID is required")
        self.add_queryset(
            key=key,
            queryset=PlanningTemplateItem.objects.filter(template__id=planning_template_id),
            values=["id","name"],
            search=self.request.query_params.get("planning_template_item_search"),
            search_fields=["name"],
            limit=20
        )

    def add_contract(self,key='contract'):
        from project_management.planning_and_forecasting.models.construction_contract import Contract
        self.require_company()
        qs = Contract.objects.filter(company__id=self.company_id)
        project_code = (self.request.query_params.get("project_code") or "").strip()
        if project_code:
            qs = qs.filter(project__project_code=project_code)
        self.add_queryset(
            key=key,
            queryset=qs,
            values=["id","contract_no","title"],
            search=self.request.query_params.get("contract_search"),
            search_fields=["contract_no","title"],
            limit=20
        )

    def  add_receipt(self,key='receipt'):
        from accounting.receipt_management.models import Receipt
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Receipt.objects.filter(company__id=self.company_id),
            values=["id","receipt_no"],
            search=self.request.query_params.get("receipt_search"),
            search_fields=["receipt_no"],
            limit=20
        )

    def add_journal_entry(self,key="journal_entry"):
        from accounting.models import JournalEntry
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=JournalEntry.objects.filter(company__id=self.company_id),
            values=["id","doc_no"],
            search=self.request.query_params.get("journal_entry_search"),
            search_fields=["doc_no"],
            limit=20
        )

    def add_bank_account(self,key="bank_account",extra_values=None):
        from accounting.bank_management.models import BankAccount
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=BankAccount.objects.filter(company__id=self.company_id).order_by("account_name"),
            values=["id","account_number","account_name",*(extra_values or [])],
            search=self.request.query_params.get("bank_account_search"),
            search_fields=["account_number","account_name"],
            limit=20
        )

    def add_payment(self,key="payment"):
        from accounting.payment_management.models import Payment
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Payment.objects.filter(company__id=self.company_id),
            values=["id","payment_no"],
            search=self.request.query_params.get("payment_search"),
            search_fields=["payment_no"],
            limit=20
        )

    def add_account(self,key="account"):
        from accounting.models import Account,CompanyAccountingConfig
        self.require_company()
        company_accounting_config = CompanyAccountingConfig.objects.filter(company__id=self.company_id).first()
        coa_type = getattr(company_accounting_config, "coa_type", None)
        if coa_type == 'SINGLE':
            queryset = Account.objects.filter(company__id=self.company_id,coa_entity_type='')
        elif coa_type == 'MULTIPLE':
            queryset = Account.objects.filter(company__id=self.company_id)
        else:
            queryset = Account.objects.none()
        
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","code","name"],
            search=self.request.query_params.get("account_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_root_account(self,key="account"):
        from accounting.models import Account,CompanyAccountingConfig
        self.require_company()
        company_accounting_config = CompanyAccountingConfig.objects.filter(company__id=self.company_id).first()
        coa_type = getattr(company_accounting_config, "coa_type", None)
        if coa_type == 'SINGLE':
            queryset = Account.objects.filter(company__id=self.company_id,coa_entity_type='',parent=None)
        elif coa_type == 'MULTIPLE':
            queryset = Account.objects.filter(company__id=self.company_id,parent = None)
        else:
            queryset = Account.objects.none()

        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","code","name"],
            search=self.request.query_params.get("account_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_subsidiary_entity(self,key="subsidiary_entity"):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=SubsidiaryEntity.objects.filter(company__id=self.company_id),
            values=["id","code","display_name"],
            search=self.request.query_params.get("subsidiary_entity_search"),
            search_fields=["code","display_name"],
            limit=20
        )

    def add_subcontractor_package(self,key="subcontractor_package"):
        from project_management.planning_and_forecasting.models import SubcontractPackage
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=SubcontractPackage.objects.filter(project__project_code=self.project_code),
            values=["id","package_no","title"],
            search=self.request.query_params.get("subcontractor_package_search"),
            search_fields=["package_no","title"],
            limit=20
        )

    def add_vendor(self,key="vendor"):
        from supplier_management.models import Vendor
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Vendor.objects.filter(company__id=self.company_id),
            values=["id","vendor_code","supplier_name"],
            search=self.request.query_params.get("vendor_search"),
            search_fields=["vendor_code","supplier_name"],
            limit=20
        )

    def add_vendor_type(self,key="vendor_type"):
        from supplier_management.models import VendorType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=VendorType.objects.filter(company__id=self.company_id),
            values=['id','code','name'],
            search=self.request.query_params.get('vendor_type_search'),
            search_fields=['code','name'],
            limit=20
        )

    def add_team(self,key="team"):
        from project_management.planning_and_forecasting.models import Team
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Team.objects.filter(company__id=self.company_id),
            values=["id","code","name"],
            search=self.request.query_params.get("team_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_wip_relief_document(self,key="wip_relief_document"):
        from project_management.planning_and_forecasting.models import WIPReliefDocument
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=WIPReliefDocument.objects.filter(project__project_code=self.project_code),
            values=["id","relief_no"],
            search=self.request.query_params.get("wip_relief_document_search"),
            search_fields=["relief_no"],
            limit=20
        )

    def add_scope_change_request(self,key="scope_change_request"):
        from project_management.planning_and_forecasting.models import ScopeChangeRequest
        self.require_project()
        self.add_queryset(
            key=key,
            queryset=ScopeChangeRequest.objects.filter(project__project_code=self.project_code),
            values=["id","cr_number","title"],
            search=self.request.query_params.get("scope_change_request_search"),
            search_fields=["cr_number","title"],
            limit=20
        )

    def add_resource(self,key="resource"):
        from project_management.planning_and_forecasting.models import Resource
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=Resource.objects.filter(company__id=self.company_id),
            values=["id",'code','name'],
            search=self.request.query_params.get("resource_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_materia_issue(self,key="material_issue"):
        from inventory_management.material_issue.models import MaterialIssue
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=MaterialIssue.objects.filter(company__id=self.company_id),
            values=["id","issue_no"],
            search=self.request.query_params.get("material_issue_search"),
            search_fields=["issue_no"],
            limit=20
        )

    def add_item_category(self,key="item_category"):
        from inventory_management.models import ItemCategory
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=ItemCategory.objects.filter(company__id=self.company_id).order_by("name"),
            values=["id","code","name"],
            search=self.request.query_params.get("item_category_search"),
            search_fields=["code","name"],
            limit=20
        )

    def add_content_type(self,key="content_type"):
        from django.contrib.contenttypes.models import ContentType
        from django.db.models import Q
        from hrm_bridge.models import HRMTaskType

        HRM_BRIDGE_MODEL = 'hrmtasksnapshot'
        search = self.request.query_params.get("content_type_search")
        model_name = self.request.query_params.get('model_name')

        # The generic HRM bridge ContentType is excluded from the normal list
        # and expanded below into one row per registered HRM workflow instead
        # — every workflow shares that one ContentType, so listing it bare
        # would just show an unusable single "Hrm Task Snapshot" entry.
        queryset = ContentType.objects.exclude(app_label='hrm_bridge', model=HRM_BRIDGE_MODEL)
        if model_name:
            queryset = queryset.filter(model=model_name)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","model"],
            search=search,
            search_fields=["model","app_label"],
            limit=20
        )
        # Enrich each row with a human-readable label (the model's verbose_name,
        # e.g. "Material Issue") so pickers show proper names instead of the raw
        # content-type slug ("materialissue"). verbose_name lives on the model class,
        # not the DB row, so it can't be pulled via .values() above.
        results = self.data.get(key, {}).get("results", [])
        if results:
            ct_map = {
                ct.id: ct
                for ct in ContentType.objects.filter(id__in=[r["id"] for r in results])
            }
            for row in results:
                ct = ct_map.get(row["id"])
                model_class = ct.model_class() if ct else None
                if model_class is not None:
                    row["label"] = model_class._meta.verbose_name.title()
                else:
                    row["label"] = (row.get("model") or "").replace("_", " ").title()
                row["task_type_id"] = None

        # Fold every registered HRM workflow into this same flat list — one
        # call, one dropdown. All these rows share the HRMTaskSnapshot
        # ContentType id; task_type_id is what actually distinguishes them,
        # and the create payload sends both (task_content_type + task_type).
        if not model_name or model_name == HRM_BRIDGE_MODEL:
            hrm_content_type = ContentType.objects.filter(
                app_label='hrm_bridge', model=HRM_BRIDGE_MODEL
            ).first()
            if hrm_content_type:
                hrm_task_types = HRMTaskType.objects.filter(is_active=True)
                if search:
                    hrm_task_types = hrm_task_types.filter(
                        Q(key__icontains=search) | Q(label__icontains=search)
                    )
                hrm_rows = [
                    {
                        "id": hrm_content_type.id,
                        "model": hrm_content_type.model,
                        "label": task_type.label,
                        "task_type_id": task_type.id,
                    }
                    for task_type in hrm_task_types
                ]
                if hrm_rows:
                    bucket = self.data.setdefault(key, {"results": [], "count": 0})
                    bucket["results"].extend(hrm_rows)
                    bucket["count"] = bucket.get("count", 0) + len(hrm_rows)

    # ── inventory ─────────────────────────────────────────────────────────────

    def add_warehouse(self, key="warehouses", queryset=None, location_scoped=True,
                      project_code=None, extra_values=None):
        from inventory_management.warehouse_management.models import Warehouse
        self.require_company()
        if queryset is None:
            queryset = Warehouse.objects.filter(project__project_type__company__id=self.company_id)
            if location_scoped:
                queryset = queryset.filter(project__project_location__in=self.user_locations)
        if project_code:
            queryset = queryset.filter(project__project_code=project_code)
        self.add_list(
            key=key,
            queryset=queryset.order_by("name"),
            values=["id", "code", "name", *(extra_values or [])],
            search_fields=["code", "name"],
        )

    def add_bin_location(self, key="bin_locations", warehouse_id=None):
        from inventory_management.warehouse_management.models import BinLocation
        self.require_company()
        warehouse_id = warehouse_id or self.param("warehouse_id")
        queryset = BinLocation.objects.filter(warehouse__project__project_type__company__id=self.company_id)
        if warehouse_id:
            queryset = queryset.filter(warehouse__id=warehouse_id)
        self.add_list(
            key=key,
            queryset=queryset.order_by("code"),
            values=["id", "code", "name"],
            search_fields=["code", "name"],
        )

    def add_batch(self, key="batch", item_id=None):
        from inventory_management.models import Batch
        from django.db.models import F
        self.require_company()
        item_id = item_id or self.param("item_id")
        queryset = Batch.objects.filter(company__id=self.company_id)
        if item_id:
            queryset = queryset.filter(item__id=item_id)
        self.add_list(
            key=key,
            queryset=queryset.annotate(item_name=F("item__name")).order_by("batch_number"),
            values=["id", "batch_number", "item_name"],
            search_fields=["batch_number"],
        )

    def add_item_sub_category(self, key="item_sub_categories", category_id=None):
        from inventory_management.models import ItemSubCategory
        self.require_company()
        category_id = category_id or self.param("category_id")
        queryset = ItemSubCategory.objects.filter(category__company__id=self.company_id)
        if category_id:
            queryset = queryset.filter(category__id=category_id)
        self.add_list(
            key=key,
            queryset=queryset.order_by("name"),
            values=["id", "code", "name", "category_id"],
            search_fields=["code", "name"],
        )

    def add_tax_code(self, key="tax_codes", queryset=None):
        from accounting.tax_management.models import TaxCode
        self.require_company()
        if queryset is None:
            queryset = TaxCode.objects.filter(company__id=self.company_id)
        self.add_list(
            key=key,
            queryset=queryset.order_by("code"),
            values=["id", "code", "name"],
            search_fields=["code", "name"],
        )

    def build(self):
        return self.data
