from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializers.boq_budgeting_header_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine,ERPSignatoryApproval
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from ..models import BOQBudgetVersion,BOQBudgetingLine
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from sync_consumer.utils import HRMServiceClient
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from ...models import Project
from ...serializers.project_serializers import ProjectListSerializer
from ...boq_management.models import BOQHeader,BOQHeaderLineItem
from ...boq_management.serializers.boq_header_serializer import BOQHeaderListSerializer
from ...boq_management.serializers.boq_header_lineitem_serializer import BOQHeaderLineItemsListSerializer
from django.db.models import Sum
from decimal import Decimal
import logging
logger = logging.getLogger(__name__)

NOTIFICATION_LINK_DICT = {
    'BOQ Budget Version': 'project-management/budget-management/budget-items/{id}?company_id={company_id}'
}

class BOQBudgetingHeaderUtils:
    """Utils for BOQ Budgeting Header operations"""

    hrm_server = HRMServiceClient()
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(self.request)
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            project_code = self.request.query_params.get('project_code')
            boq_header_pk = self.request.query_params.get('boq_header_pk')

            if company_id:
                informations['projects'] = self._get_projects(company_id)
                if project_code:
                    informations['boq_headers'] = self._get_boq_headers(project_code)
                if boq_header_pk:
                    informations['boq_header_items'] = self._get_boq_header_items(boq_header_pk)
            informations['status'] = [label for value, label in BOQBudgetingHeader.BOQ_BUDGETING_STATUS_CHOICES]
            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data

            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from BOQ Budgeting Header Utils: {str(e)}",exc_info=True)
            raise

    def _get_projects(self,company_id):
        try:
            projects = Project.objects.filter(project_type__company__id=company_id)
            return ProjectListSerializer(projects,many=True).data
        except Exception as e:
            logger.error(f"Error getting projects from BOQ Budgeting Header Utils: {str(e)}",exc_info=True)
            raise
    
    def _get_boq_headers(self,project_code):
        try:
            boq_headers = BOQHeader.objects.filter(project__project_code=project_code)
            return BOQHeaderListSerializer(boq_headers,many=True).data
        except Exception as e:
            raise
    
    def _get_boq_header_items(self,boq_header_pk):
        try:
            boq_header_items = BOQHeaderLineItem.objects.filter(boq_header__pk=boq_header_pk)
            return BOQHeaderLineItemsListSerializer(boq_header_items,many=True).data
        except Exception as e:
            raise
    
    def fetch_boq_budgeting_headers(self, boq_header_code = None,project_code=None, filters=None):
        """Fetch boq headers with optional filters"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            SystemManager._check_user_company_permission(self.user_companies,company_id)

            queryset = BOQBudgetingHeader.objects.select_related('boq_header_line__boq_header','boq_header_line__boq_header__project','created_by').all()
            queryset = queryset.filter(boq_header_line__boq_header__project__project_type__company__id=company_id)
            if boq_header_code:
                queryset = queryset.filter(boq_header_line__boq_header__code=boq_header_code)
            if project_code:
                queryset = queryset.filter(boq_header_line__boq_header__project__project_code=project_code)
                 
            # Apply additional filters
            if filters:
                if filters.get('status'):
                    queryset = queryset.filter(status=filters['status'].lower())
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(title__icontains=search_term)|
                        Q(boq_header_line__boq_header__code__icontains=search_term)|
                        Q(boq_header_line__boq_header__project__project_code__icontains=search_term)
                    )
            
            queryset = queryset.order_by('-created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQBudgetingHeaderListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def get_boq_budgeting_header_detail(self, pk):
        """Get detailed information about a boq budgeting header"""
        try:
            boq_budgeting_header = SystemManager.validate_user_access(BOQBudgetingHeader,pk,self.user_companies,{"boq_header_line__boq_header__project__project_type__company__in":self.user_companies})
            serializer = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request})
            return serializer.data
        except BOQBudgetingHeader.DoesNotExist:
            raise ValidationError(f"BOQ Budgeting Header with ID {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_boq_budgeting_header(self, payload):
        """Create a new boq budgeting header"""
        try:
            if not self.user_company:
                raise ValidationError("Permission Denied: No Company Found")
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            payload['created_by'] = self.request.user
            serializer = BOQBudgetingHeaderCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.create_boq_budget_version(payload,instance)
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return BOQBudgetingHeaderDetailSerializer(instance,context={'request':self.request}).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def create_boq_budget_version(self,payload,instance: BOQBudgetingHeader):
        from ..models import BOQBudgetVersion
        from snapshot.models import EmployeeModelSnapshot
        try:
            SystemManager._check_user_company_permission(self.user_companies,instance.boq_header_line.boq_header.project.project_type.company.pk)
            existing_boq_budgeting_headers = BOQBudgetingHeader.objects.filter(boq_header_line=instance.boq_header_line,status='draft').exclude(pk=instance.pk)
            if existing_boq_budgeting_headers.exists():
                raise ValidationError("BOQ Budgeting Header already exists with Draft status")
            BOQBudgetVersion.objects.create(
                budget_header=instance,
                version_no = 1,
                created_by = EmployeeModelSnapshot.objects.get(employee_id=payload['created_by'])
            )
        except Exception:
            raise

    @transaction.atomic
    def update_boq_budgeting_header(self, boq_budgeting_header, payload):
        """Update an existing boq budgeting header"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            previous_data = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request}).data
            
            serializer = BOQBudgetingHeaderUpdateSerializer(boq_budgeting_header, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = BOQBudgetingHeaderDetailSerializer(instance,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "BOQ Budgeting Header updated successfully.", BOQBudgetingHeaderDetailSerializer(instance,context={'request':self.request}).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def submit_for_approval(self,boq_budgeting_header_version: BOQBudgetVersion):
        """Submit for signatory approval"""
        try:
            # Validation
            company = boq_budgeting_header_version.budget_header.boq_header_line.boq_header.project.project_type.company
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
            returned_data = {}
            boq_budgeting_header_line_items_count = BOQBudgetingLine.objects.filter(
                    boq_budgeting_header=boq_budgeting_header_version.budget_header,
                    version_id=boq_budgeting_header_version
                ).count()
            if boq_budgeting_header_line_items_count == 0:
                return False,"BOQ Budgeting Header has no line items",returned_data

            content_type = ContentType.objects.get_for_model(boq_budgeting_header_version)
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)

            boq_budgeting_header_version.version_status = 'submitted'
            boq_budgeting_header_version.save()

            submitter = boq_budgeting_header_version.created_by
            BOQBudgetingHeaderUtils._create_submitter_approval(boq_budgeting_header_version, content_type, submitter)
            context = self.erp_signatory_approval_utils._prepare_context(engine, boq_budgeting_header_version, content_type)
            ERPSignatoryApproval.create_approvals_for_task(boq_budgeting_header_version, engine, context)

            if not BOQBudgetVersion.objects.filter(budget_header=boq_budgeting_header_version.budget_header).count() > 1:
                boq_budgeting_header_version.budget_header.status = 'submitted'
                boq_budgeting_header_version.budget_header.save()

            returned_data = {
                "boq_budgeting_header_id": boq_budgeting_header_version.pk,
                "boq_budgeting_version_number": boq_budgeting_header_version.version_no,
                "approval_status": ERPSignatoryApproval.get_task_status(boq_budgeting_header_version)
            }
            return True, "BOQ Budgeting Header submitted for approval", returned_data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def unsubmit_for_approval(self,boq_budgeting_header_version: BOQBudgetVersion):
        """UnSubmit for signatory approval"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_header_version.budget_header.boq_header_line.boq_header.project.project_type.company.pk)
            # Validation
            returned_data = {}
            is_deleted, message = ERPSignatoryApproval.delete_all_approvals(boq_budgeting_header_version)
            if is_deleted:
                boq_budgeting_header_version.budget_header.status = 'draft'
                boq_budgeting_header_version.budget_header.save()
            returned_data = {
                "boq_budgeting_header_id": boq_budgeting_header_version.pk,
                "boq_budgeting_version_number": boq_budgeting_header_version.version_no,
                "boq_budgeting_header_status": boq_budgeting_header_version.budget_header.status,
                "is_unsubmitted":is_deleted,
                "message":"BOQ Budgeting Header unsubmitted for approval" if is_deleted else "Some Layer has already Approved. Cannot Unsubmit Now."
            }
            return True, "BOQ Budgeting Header unsubmitted for approval", returned_data 
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def resubmit_after_approved(self, approved_version: BOQBudgetVersion):
        try:
            boq_budgeting_header = approved_version.budget_header
            company = boq_budgeting_header.boq_header_line.boq_header.project.project_type.company
            SystemManager._check_user_company_permission(self.user_companies, company.pk)

            if approved_version.version_status != 'approved':
                return False, "Only an approved version can be revised this way.", {}

            if boq_budgeting_header.status != 'approved':
                return False, "Budget header must be in approved state to create a revision.", {}

            existing_draft = BOQBudgetVersion.objects.filter(
                budget_header=boq_budgeting_header,
                version_status='draft'
            ).order_by('-version_no').first()
            if existing_draft:
                return False, "A draft version already exists. Submit or discard it before creating a new revision.", {}

            approved_version.version_status = 'superseded'
            approved_version.save()

            boq_budgeting_header.status = 'draft'
            boq_budgeting_header.save()

            max_version_no = BOQBudgetVersion.objects.filter(
                budget_header=boq_budgeting_header
            ).order_by('-version_no').values_list('version_no', flat=True).first() or 0

            from snapshot.models import EmployeeModelSnapshot
            requester = EmployeeModelSnapshot.objects.get(employee_id=self.request.user.username)

            new_version = BOQBudgetVersion.objects.create(
                budget_header=boq_budgeting_header,
                version_no=max_version_no + 1,
                version_status='draft',
                created_by=requester,
            )

            for line in BOQBudgetingLine.objects.filter(
                boq_budgeting_header=boq_budgeting_header,
                version_id=approved_version
            ):
                BOQBudgetingLine.objects.create(
                    boq_budgeting_header=boq_budgeting_header,
                    version_id=new_version,
                    boq_item=line.boq_item,
                    planned_quantity=line.planned_quantity,
                    unit=line.unit,
                    planned_rate=line.planned_rate,
                    planned_cost=line.planned_cost,
                    consumption=line.consumption,
                    boq_item_type=line.boq_item_type,
                )

            returned_data = {
                "boq_budgeting_header_id": boq_budgeting_header.pk,
                "new_version_id": new_version.pk,
                "new_version_number": new_version.version_no,
                "new_version_status": new_version.version_status,
                "header_status": boq_budgeting_header.status,
            }
            return True, "New draft version created from approved budget. Edit and submit for approval.", returned_data

        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def resubmit_for_approval(self,previous_version: BOQBudgetVersion,boq_budgeting_header: BOQBudgetingHeader):
        """Request for new approval after entire workfloq has been approved/rejected"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            previous_version.version_status = 'revised'
            previous_version.save()

            latest_version = BOQBudgetVersion.objects.filter(
                budget_header=boq_budgeting_header,
                version_status='draft'
            ).order_by('-version_no').first()

            if not latest_version:
                max_version_no = BOQBudgetVersion.objects.filter(
                    budget_header=boq_budgeting_header
                ).order_by('-version_no').values_list('version_no', flat=True).first() or 0

                latest_version = BOQBudgetVersion.objects.create(
                    budget_header=boq_budgeting_header,
                    version_no=max_version_no + 1,
                    version_status='draft',
                    created_by=previous_version.created_by,
                )
                for line in BOQBudgetingLine.objects.filter(boq_budgeting_header=boq_budgeting_header, version_id=previous_version):
                    BOQBudgetingLine.objects.create(
                        boq_budgeting_header=boq_budgeting_header,
                        version_id=latest_version,
                        boq_item=line.boq_item,
                        planned_quantity=line.planned_quantity,
                        unit=line.unit,
                        planned_rate=line.planned_rate,
                        planned_cost=line.planned_cost,
                        consumption=line.consumption,
                        boq_item_type=line.boq_item_type,
                    )

            returned_data = {}
            boq_budgeting_header_line_items_count = BOQBudgetingLine.objects.filter(
                    boq_budgeting_header=latest_version.budget_header,
                    version_id=latest_version
                ).count()
            if boq_budgeting_header_line_items_count == 0:
                return False,"BOQ Budgeting Header has no line items",returned_data
            latest_version.version_status = 'submitted'
            latest_version.save()

            content_type = ContentType.objects.get_for_model(previous_version)
            ERPSignatoryApproval.all_objects.filter(
                task_content_type=content_type,
                task_object_id=str(previous_version.pk)
            ).update(task_object_id=str(latest_version.pk))

            ERPSignatoryApproval.reset_all_approvals(latest_version)

            from snapshot.models import EmployeeModelSnapshot
            submitter = EmployeeModelSnapshot.objects.get(employee_id=self.request.user.employee_id)
            BOQBudgetingHeaderUtils._auto_approve_submitter_layer(latest_version, submitter, content_type)

            if not BOQBudgetVersion.objects.filter(budget_header=latest_version.budget_header).count() > 1:
                latest_version.budget_header.status = 'submitted'
                latest_version.budget_header.save()

            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approval Required for {model_name}."
            description = f"{model_name} requires approval."
            ERPSignatoryApproval.notify_current_layer(latest_version,title,description,model_name)

            returned_data = {
                "boq_budgeting_header_id": latest_version.pk,
                "boq_budgeting_version_number": latest_version.version_no,
                "approval_status": ERPSignatoryApproval.get_task_status(latest_version)
            }
            return True, "BOQ Budgeting Header submitted for approval", returned_data 
            
        except ValidationError:
            raise
        except Exception:
            raise

    def can_resubmit_for_approval(self,boq_budget_version: BOQBudgetVersion):
        """Checks if resubmitting is allowed — latest version must be draft and not the first version"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budget_version.budget_header.boq_header_line.boq_header.project.project_type.company.pk)
            if boq_budget_version.version_status == 'draft' and boq_budget_version.version_no > 1:
                return True
            return False
        except ValidationError:
            return False
        except Exception:
            return False
        
    @staticmethod
    def fetch_project_managers(task_object_id):
        version = BOQBudgetVersion.objects.select_related(
            'budget_header__boq_header_line__boq_header__project'
        ).get(pk=task_object_id)
        project = version.budget_header.boq_header_line.boq_header.project
        return [project.manager] if project.manager else []

    @staticmethod
    def _create_submitter_approval(version: BOQBudgetVersion, content_type, submitter):
        """Sequence 0 — submitter layer, auto-approved immediately on submit."""
        now = timezone.now()
        approval = ERPSignatoryApproval.objects.create(
            task_content_type=content_type,
            task_object_id=str(version.pk),
            layer=None,
            role_type='submitter',
            sequence=0,
            status='Approved',
            action_by=submitter,
            action_by_employee_id=submitter.employee_id,
            action_by_name=submitter.employee_full_name,
            action_by_department=submitter.employee_department_name,
            action_by_designation=submitter.employee_designation_title,
            action_at=now,
            approver_employee_id=submitter.employee_id,
            approver_name=submitter.employee_full_name,
            approver_company=submitter.company_name,
            approver_department=submitter.employee_department_name,
            approver_designation=submitter.employee_designation_title,
            comments='Auto-approved on submission.',
            meta_data={
                now.isoformat(): {
                    'employee_id': submitter.employee_id,
                    'employee_name': submitter.employee_full_name,
                    'employee_company': submitter.company_name,
                    'layer_previous_status': 'Pending',
                    'layer_new_status': 'Approved',
                    'role_type': 'submitter',
                    'layer_number': 0,
                    'comment': 'Auto-approved on submission.',
                    'auto': 'Auto-approved on submission.',
                }
            },
        )
        approval.role_approvers.add(submitter)

    @staticmethod
    def _auto_approve_submitter_layer(version: BOQBudgetVersion, submitter, content_type):
        """On resubmission, re-auto-approve sequence-0 (submitter) layer of the new round."""
        for approval in ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(version.pk),
            sequence=0,
            status='Pending',
        ):
            now = timezone.now()
            approval.status = 'Approved'
            approval.action_by = submitter
            approval.action_by_employee_id = submitter.employee_id
            approval.action_by_name = submitter.employee_full_name
            approval.action_by_department = submitter.employee_department_name
            approval.action_by_designation = submitter.employee_designation_title
            approval.action_at = now
            approval.comments = 'Auto-approved on resubmission.'
            approval.meta_data[now.isoformat()] = {
                'employee_id': submitter.employee_id,
                'employee_name': submitter.employee_full_name,
                'employee_company': submitter.company_name,
                'layer_previous_status': 'Pending',
                'layer_new_status': 'Approved',
                'role_type': 'submitter',
                'layer_number': 0,
                'comment': 'Auto-approved on resubmission.',
                'auto': 'Auto-approved on resubmission.',
            }
            approval.save()
            approval.role_approvers.set([submitter])

    @staticmethod
    @transaction.atomic
    def post_approval_logic(boq_budget_version_id: BOQBudgetVersion):
        """Worflow after BOQ Budgeting Header gets approved from signatories"""
        try:
            boq_budget_version = BOQBudgetVersion.objects.select_related('budget_header').get(pk=boq_budget_version_id)
            boq_budget_version.version_status = 'approved'
            boq_budget_version.save()

            boq_budget_header = boq_budget_version.budget_header
            boq_budget_header.status = 'approved'
            boq_budget_header.save()

            #notify created by
            created_by = boq_budget_version.created_by
            content_type = ContentType.objects.get_for_model(boq_budget_version)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approvals Approved for {model_name}."
            description = f"{model_name} has been Approved."

            path_template = NOTIFICATION_LINK_DICT.get(model_name)
            if not path_template:
                raise ValidationError("Notification link not created")

            api_endpoint = 'sync_provider/send-notification/'
            company_id = CompanyModelSnapShot.objects.get(reference_id=created_by.company_reference_id).id
            format_data = {
                "id": boq_budget_header.pk,
                "company_id": company_id
            }
            try:
                link = path_template.format(**format_data)
            except KeyError as e:
                raise ValidationError(f"Missing key in URL template: {e}")
            payload = {
                'employee_id':created_by.employee_id,
                'company_id':created_by.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            sent_notification = BOQBudgetingHeaderUtils.hrm_server.post(api_endpoint,payload)
            if not sent_notification:
                raise ValidationError("Notification not sent")

        except ValidationError:
            raise
        except BOQBudgetVersion.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(boq_budget_version_id: BOQBudgetVersion):
        """Worflow after BOQ Budgeting Header gets rejected from signatories"""
        try:
            boq_budget_version = BOQBudgetVersion.objects.select_related('budget_header').get(pk=boq_budget_version_id)
            boq_budget_version.version_status = 'rejected'
            boq_budget_version.save()

            boq_budget_header = boq_budget_version.budget_header
            boq_budget_header.status = 'draft'
            boq_budget_header.save()

            existing_newer_draft = BOQBudgetVersion.objects.filter(
                budget_header=boq_budget_header,
                version_status='draft',
                version_no__gt=boq_budget_version.version_no
            ).first()

            if not existing_newer_draft:
                max_version_no = BOQBudgetVersion.objects.filter(
                    budget_header=boq_budget_header
                ).order_by('-version_no').values_list('version_no', flat=True).first() or 0

                new_version = BOQBudgetVersion.objects.create(
                    budget_header=boq_budget_header,
                    version_no=max_version_no + 1,
                    version_status='draft',
                    created_by=boq_budget_version.created_by,
                )
                previous_line_items = BOQBudgetingLine.objects.filter(
                    boq_budgeting_header=boq_budget_header,
                    version_id=boq_budget_version
                )
                for line in previous_line_items:
                    BOQBudgetingLine.objects.create(
                        boq_budgeting_header=boq_budget_header,
                        version_id=new_version,
                        boq_item=line.boq_item,
                        planned_quantity=line.planned_quantity,
                        unit=line.unit,
                        planned_rate=line.planned_rate,
                        planned_cost=line.planned_cost,
                        consumption=line.consumption,
                        boq_item_type=line.boq_item_type,
                    )

            #notify created by
            created_by = boq_budget_version.created_by
            content_type = ContentType.objects.get_for_model(boq_budget_version)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approval Rejected for {model_name}."
            description = f"{model_name} has been Rejected. You can resubmit after adjustments"
            
            path_template = NOTIFICATION_LINK_DICT.get(model_name)
            if not path_template:
                raise ValidationError("Notification link not created")
            
            
            api_endpoint = 'sync_provider/send-notification/'
            company_id = CompanyModelSnapShot.objects.get(reference_id=created_by.company_reference_id).id
            format_data = {
                "id": boq_budget_header.pk,
                "company_id": company_id
            }
            try:
                link = path_template.format(**format_data)
            except KeyError as e:
                raise ValidationError(f"Missing key in URL template: {e}")
            payload = {
                'employee_id':created_by.employee_id,
                'company_id':created_by.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            sent_notification = BOQBudgetingHeaderUtils.hrm_server.post(api_endpoint,payload)
            if not sent_notification:
                raise ValidationError("Notification not sent")
            
        except ValidationError:
            raise
        except BOQBudgetVersion.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    def get_status_of_boq_budget_version(boq_budget_version_id: BOQBudgetVersion):
        try:
            boq_budget_version = BOQBudgetVersion.objects.select_related('budget_header').get(pk=boq_budget_version_id)
            return boq_budget_version.version_status
        except ValidationError:
            raise
        except BOQBudgetVersion.DoesNotExist:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_boq_budgeting_header(self, boq_budgeting_header: BOQBudgetingHeader):
        """Delete a boq header, i.e change status to 'Deleted' """
        try:
            # Check if there are boq line items under this boq header
            # boq_budgeting_header_lineitems_count = boq_budgeting_header.boq_budgeting_header.count()
            # if boq_budgeting_header_lineitems_count > 0:
            #     return False, f"Cannot delete BOQ Budgeting Header. {boq_budgeting_header_lineitems_count} boq budgeting header lineitem(s) are under this boq budgeting header."
            
            if boq_budgeting_header.status == 'approved':
                raise ValidationError("Budget Approved. Cannot be deleted")
            
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            if boq_budgeting_header.status == 'deleted':
                raise BOQBudgetingHeader.DoesNotExist

            previous_data = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request}).data
            boq_budgeting_header.status = 'deleted'
            boq_budgeting_header.save()
            changed_data = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=boq_budgeting_header,
                changes=changes
            )
            return True, "BOQ Budgeting Header deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def change_boq_budgeting_header_status(self, boq_budgeting_header: BOQBudgetingHeader, new_status):
        """Change the status of a BOQ Budgeting Header"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            if new_status not in dict(BOQBudgetingHeader.BOQ_BUDGETING_STATUS_CHOICES):
                return False, f"Invalid status: {new_status}"
            
            previous_data = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request}).data
            old_status = boq_budgeting_header.status
            
            boq_budgeting_header.status = new_status
            boq_budgeting_header.save()
            
            # Log audit action
            changed_data = BOQBudgetingHeaderDetailSerializer(boq_budgeting_header,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=boq_budgeting_header,
                changes=changes,
                operation=f"Status change from {old_status} to {new_status} during approval workflow"
            )
            
            return True, f"BOQ Budgeting Header status changed from {old_status} to {new_status} during approval workflow."
        except Exception:
            raise

    def get_boq_budgeting_header_history(self,pk):
        try:
            boq_budgeting_header=SystemManager.validate_user_access(BOQBudgetingHeader,pk,self.user_companies,{"boq_header_line__boq_header__project__project_type__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(boq_budgeting_header).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":boq_budgeting_header.id,
                    "boq_code":boq_budgeting_header.boq_header.code,
                    "title":boq_budgeting_header.title,
                    "status":boq_budgeting_header.status,
                    "created_by":boq_budgeting_header.created_by.employee_full_name,
                    "total_changes":0,
                    "message":"No history available for this boq budgeting header",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "BOQ Budgeting Header created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "BOQ Budgeting Header deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "id":boq_budgeting_header.id,
                "boq_code":boq_budgeting_header.boq_header_line.boq_header.code,
                "title":boq_budgeting_header.title,
                "status":boq_budgeting_header.status,
                "created_by":boq_budgeting_header.created_by.employee_full_name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
            
            logger.info(f"Retrieved {len(formatted_history)} history records for BOQ Budgeting Header")
            
            return response_data
        
        except BOQBudgetingHeader.DoesNotExist:
            logger.warning(f"BOQ Budgeting Header with ID {pk} does not exist.")
            raise ValidationError(f"BOQ Budgeting Header with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching BOQ Budgeting Header history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching BOQ Budgeting Header history: {str(e)}", exc_info=True)
            raise

    def get_version_breakdown(self, boq_budgeting_header_pk):
        try:
            
            boq_budgeting_header = BOQBudgetingHeader.objects.get(id=boq_budgeting_header_pk)
            item_type_filter = self.request.query_params.get('item_type')
            item_name_filter = self.request.query_params.get('item_name')

            all_versions = list(
                BOQBudgetVersion.objects.filter(budget_header=boq_budgeting_header).order_by('version_no')
            )

            if not all_versions:
                return {'versions': [], 'item_types': [], 'grand_totals': [], 'filters': {}}

            version_ids = [v.pk for v in all_versions]

            BOQ_ITEM_TYPE_LABELS = dict(BOQBudgetingLine.BOQ_ITEM_TYPE)
            
            all_line_items_base = BOQBudgetingLine.objects.select_related('boq_item').filter(
                boq_budgeting_header=boq_budgeting_header,
                version_id__in=version_ids
            )
            distinct_item_types_qs = (
                all_line_items_base
                .exclude(boq_item_type__isnull=True)
                .values_list('boq_item_type', flat=True)
                .distinct()
            )
            available_item_types = [
                {'value': itype, 'label': BOQ_ITEM_TYPE_LABELS.get(itype, itype.replace('_', ' ').title())}
                for itype in distinct_item_types_qs
            ]
            distinct_items_qs = (
                all_line_items_base
                .values('boq_item__id', 'boq_item__name', 'boq_item_type')
                .distinct()
                .order_by('boq_item_type', 'boq_item__name')
            )
            available_items = [
                {
                    'item_id': str(row['boq_item__id']),
                    'item_name': row['boq_item__name'],
                    'item_type': row['boq_item_type'],
                    'item_type_label': BOQ_ITEM_TYPE_LABELS.get(row['boq_item_type'], ''),
                }
                for row in distinct_items_qs
            ]

            line_items_qs = all_line_items_base
            if item_type_filter:
                line_items_qs = line_items_qs.filter(boq_item_type=item_type_filter)
            if item_name_filter:
                line_items_qs = line_items_qs.filter(boq_item__name__icontains=item_name_filter)

            aggregated = line_items_qs.values(
                'boq_item__id', 'boq_item__name', 'boq_item_type', 'version_id'
            ).annotate(
                total_planned_quantity=Sum('planned_quantity'),
                total_planned_cost=Sum('planned_cost')
            )

            # {item_type: {item_id: {item_name, version_data: {version_id: {qty, cost}}}}}
            item_type_map = {}
            for row in aggregated:
                itype = row['boq_item_type'] or 'uncategorized'
                item_id = str(row['boq_item__id'])
                version_id = str(row['version_id'])

                if itype not in item_type_map:
                    item_type_map[itype] = {}
                if item_id not in item_type_map[itype]:
                    item_type_map[itype][item_id] = {
                        'item_id': item_id,
                        'item_name': row['boq_item__name'],
                        'version_data': {}
                    }
                item_type_map[itype][item_id]['version_data'][version_id] = {
                    'total_planned_quantity': row['total_planned_quantity'],
                    'total_planned_cost': row['total_planned_cost'],
                }

            def get_trend(current, previous):
                if previous is None or current is None:
                    return None
                if current > previous:
                    return 'up'
                elif current < previous:
                    return 'down'
                return 'same'

            # Grand totals per version (accumulated across all items)
            grand_totals_acc = {str(v.pk): {'qty': Decimal('0'), 'cost': Decimal('0')} for v in all_versions}

            item_types_result = []
            for itype, items_dict in item_type_map.items():
                items_result = []
                for item_id, item_data in items_dict.items():
                    version_entries = []
                    prev_qty = None
                    prev_cost = None

                    for v in all_versions:
                        vid = str(v.pk)
                        vdata = item_data['version_data'].get(vid)
                        qty = vdata['total_planned_quantity'] if vdata else Decimal('0')
                        cost = vdata['total_planned_cost'] if vdata else Decimal('0')

                        version_entries.append({
                            'version_id': vid,
                            'version_no': v.version_no,
                            'total_planned_quantity': str(qty),
                            'total_planned_cost': str(cost),
                            'quantity_trend': get_trend(qty, prev_qty),
                            'cost_trend': get_trend(cost, prev_cost),
                        })

                        grand_totals_acc[vid]['qty'] += qty
                        grand_totals_acc[vid]['cost'] += cost

                        prev_qty = qty
                        prev_cost = cost

                    items_result.append({
                        'item_id': item_id,
                        'item_name': item_data['item_name'],
                        'versions': version_entries,
                    })

                item_types_result.append({
                    'item_type': itype,
                    'item_type_label': BOQ_ITEM_TYPE_LABELS.get(itype, itype.replace('_', ' ').title()),
                    'items': items_result,
                })

            # Build grand totals list with trends
            grand_totals_list = []
            prev_gt_qty = None
            prev_gt_cost = None
            for v in all_versions:
                vid = str(v.pk)
                qty_val = grand_totals_acc[vid]['qty']
                cost_val = grand_totals_acc[vid]['cost']
                grand_totals_list.append({
                    'version_id': vid,
                    'version_no': v.version_no,
                    'total_planned_quantity': str(qty_val),
                    'total_planned_cost': str(cost_val),
                    'quantity_trend': get_trend(qty_val, prev_gt_qty),
                    'cost_trend': get_trend(cost_val, prev_gt_cost),
                })
                prev_gt_qty = qty_val
                prev_gt_cost = cost_val

            versions_info = [
                {
                    'id': str(v.pk),
                    'version_no': v.version_no,
                    'version_status': v.version_status,
                    'label': f'V{v.version_no}',
                }
                for v in all_versions
            ]

            return {
                'versions': versions_info,
                'item_types': item_types_result,
                'grand_totals': grand_totals_list,
                'filters': {
                    'available_item_types': available_item_types,
                    'available_items': available_items,
                    'applied_item_type': item_type_filter,
                    'applied_item_name': item_name_filter,
                },
            }

        except Exception as e:
            logger.error(f"Unexpected error while getting version breakdown: {str(e)}", exc_info=True)
            raise