import logging
from django.db import models
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from django.utils.text import capfirst
from sync_consumer.utils import HRMServiceClient
from django.db import transaction

_signatory_logger = logging.getLogger(__name__)

NOTIFICATION_APPROVAL_LINK_DICT = {
    'Voucher':              'accounting/voucher-details/{id}/',
    'BOQ Budget Version':   'project-management/budget-management/budget-items/{id}?company_id={company_id}',
    'Asset Request':        'asset-management/all-asset-requests/{id}?company={company_id}',
    'Asset Return Request': 'asset-management/all-asset-return-requests/{id}?company={company_id}',
    'Requisition':          'requisition-management/requisition-details/{id}?company_id={company_id}',
    'Purchase Order':       'procurement-management/purchase-order/{id}?company_id={company_id}',
    'Goods Receipt Note':             'inventory-management/manage-meterials-received/{id}?company={company_id}',
    'Vendor Bill':                    'procurement-management/vendor-bill/{id}?company={company_id}',
    'Supplier Quotation Comparison':  'procurement-management/comparative-statement/{id}?company_id={company_id}',
    'Scope Baseline':       'planning-forecasting/projects/{project_code}/baselines/{id}',
    'Scope Change Request': 'planning-forecasting/projects/{project_code}/change-request/{id}',
    'Budget Version':       'planning-forecasting/projects/{project_code}/budget-versions/{id}',
    'Risk':                 'planning-forecasting/projects/{project_code}/risks/{id}',
    'Risk Response':        'planning-forecasting/projects/{project_code}/risks/{risk_id}/responses/{id}',
    'QC Inspection':        'inventory-management/qc-inspection/{id}?company_id={company_id}',
    'Decision Log':         'planning-forecasting/projects/{project_code}/decisions/{id}',
    'Procurement Debit Note': 'inventory-management/debit-note/{id}?company_id={company_id}',
    'Non-Conformance Report': 'planning-forecasting/projects/{project_code}/ncrs/{id}',
    'Material Issue':       'inventory-management/material-issue/{id}?company_id={company_id}',
    'Stock Transfer':       'inventory-management/stock-transfer/{id}?company_id={company_id}',
    'Stock Adjustment':     'inventory-management/stock-adjustment/{id}?company_id={company_id}',
    'Inventory GL Reconciliation': 'inventory-management/gl-reconciliation/{id}?company_id={company_id}',
    'Opening Stock':        'inventory-management/opening-stock/{id}?company_id={company_id}',
    # Phase 11 — construction execution + WIP
    'Contract':             'planning-forecasting/construction/contracts/{id}?company_id={company_id}',
    'Variation Order':      'planning-forecasting/construction/vo/{id}?company_id={company_id}',
    'Interim Payment Certificate': 'planning-forecasting/construction/ipc/{id}?company_id={company_id}',
    'Subcontractor RA Bill':       'planning-forecasting/construction/ra/{id}?company_id={company_id}',
    'WIP Relief Document':         'planning-forecasting/construction/wip-relief/{id}?company_id={company_id}',
    'Payment':                     'accounting/payment-management/{id}',
    'Receipt':                     'accounting/receipt-management/{id}',
    'Vendor Adjustment':           'procurement-management/vendor-adjustment/{id}?company={company_id}',
}

#: Approvable documents the frontend has no page for yet. Their notifications go out
#: without a link. Give one a template above, and take it off here, when its page exists.
DOCUMENTS_WITHOUT_A_PAGE = frozenset({'Audit Finding'})


def project_code_of(document, _depth=3):
    """
    Project code behind a planning document, or None.

    Most hold ``project``; the rest reach it through what they belong to (a budget version
    through its budget, a response through its risk, an NCR through the defect or record it
    was raised on). A programme-level document has none.
    """
    code = getattr(document, 'project_code', None)
    if code or document is None or not _depth:
        return code or None
    for relation in ('project', 'budget', 'risk', 'schedule', 'linked_defect', 'content_object'):
        code = project_code_of(getattr(document, relation, None), _depth - 1)
        if code:
            return code
    return None


def approval_link(task, model_name, company_id):
    """
    Frontend path for a notification about ``task``, or '' when there is no page to open.

    Never raises: a link is a convenience, and failing to build one used to abort the
    submission that asked for it.
    """
    template = NOTIFICATION_APPROVAL_LINK_DICT.get(model_name)
    if not template:
        if model_name not in DOCUMENTS_WITHOUT_A_PAGE:
            _signatory_logger.warning("No notification link is configured for %s", model_name)
        return ''
    values = {
        'id': task.get_notification_id() if hasattr(task, 'get_notification_id') else task.pk,
        'company_id': company_id,
    }
    if '{project_code}' in template:
        project_code = project_code_of(task)
        if project_code:
            values['project_code'] = project_code
    if '{risk_id}' in template and getattr(task, 'risk', None) is not None:
        values['risk_id'] = task.risk.pk
    try:
        return template.format(**values)
    except KeyError as missing:
        _signatory_logger.warning(
            "Notification for %s %s has no link: %s is unknown", model_name, task.pk, missing)
        return ''


class ERPSignatoryEngine(models.Model):

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.PROTECT,
        related_name='signatory_engines'
    )
    location = models.ForeignKey(
        LocationModelSnapshot,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='signatory_engines'
    )
    
    # What type of model/task this engine handles
    task_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        help_text='The model type this signatory engine applies to.'
    )

    # Only set when task_content_type points at the generic HRMTaskSnapshot —
    # distinguishes which HRM workflow (salary_advance, etc.) this engine is
    # for, since all HRM task types share that one ContentType. Left null for
    # ERP-native task models, which are already fully identified by
    # task_content_type alone.
    task_type = models.ForeignKey(
        'hrm_bridge.HRMTaskType',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='signatory_engines',
        help_text='Required when task_content_type is HRMTaskSnapshot; identifies which HRM workflow this engine applies to.'
    )

    name = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    # time frame for each approval to change decision
    allow_time_limit = models.BooleanField(default=False)
    time_limit = models.DurationField(null=True,blank=True)
    
    # Configurable options which can be added for more
    allow_project_manager_first_signatory = models.BooleanField(default=False)

    # If true, the caller's context['line_managers'] / context['department_heads']
    # (employees it resolved itself — e.g. HRM reading its own reporting
    # hierarchy, something the engine can't compute) are inserted as their own
    # layer, same mechanism as allow_project_manager_first_signatory above.
    allow_line_manager_first_signatory = models.BooleanField(default=False)
    allow_department_head_first_signatory = models.BooleanField(default=False)

    # if true, the project's own ProjectSignatoryLayer chain is inserted
    # (after the project manager, before this engine's own layers)
    allow_project_signatory = models.BooleanField(default=False)

    # settings for roles to override lower roles
    allow_roles_to_override = models.BooleanField(default=False)

    # Configurable options for project manager to allow override if not first
    allow_project_manager_override = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ERP Signatory Engine'
        verbose_name_plural = 'ERP Signatory Engines'
        ordering = ['company', 'task_content_type']
        # task_type is part of the identity key because every HRM workflow
        # shares one task_content_type (HRMTaskSnapshot) — without it, two
        # different HRM engines (e.g. salary_advance vs a future loan_request)
        # for the same company/location would collide.
        unique_together = ['company', 'location', 'task_content_type', 'task_type']

    def __str__(self):
        suffix = f" [{self.task_type.key}]" if self.task_type_id else ""
        return f"{self.company} - {self.task_content_type.model}{suffix} Signatory Engine"
    
    def get_layers_ordered(self):
        return self.layers.order_by('layer_number')
    
    def get_highest_layer_number(self):
        highest = self.layers.order_by('-layer_number').first()
        return highest.layer_number if highest else 0
    
    @property
    def task_type_name(self):
        # HRM engines all share one ContentType (HRMTaskSnapshot), so the
        # readable name comes from the registered task_type, not the model.
        if self.task_type_id:
            return self.task_type.label

        model_class = self.task_content_type.model_class()

        if model_class:
            return model_class._meta.verbose_name.title()

        return self.task_content_type.model.replace('_', ' ').title()


class ERPSignatoryLayer(models.Model):

    engine = models.ForeignKey(
        ERPSignatoryEngine,
        on_delete=models.CASCADE,
        related_name='layers'
    )
    layer_number = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=255, blank=True, help_text='e.g., "Manager Approval", "Finance Review"')
    signatories = models.ManyToManyField(
        EmployeeModelSnapshot,
        related_name='signatory_layers'
    )
    can_override = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ERP Signatory Layer"
        verbose_name_plural = "ERP Signatory Layers"
        ordering = ['engine', 'layer_number']
        unique_together = ['engine', 'layer_number']

    def __str__(self):
        return f"{self.engine} - Layer {self.layer_number}"

    def clean(self):
        super().clean()

        if self.pk:
            original = ERPSignatoryLayer.objects.get(pk=self.pk)

            if original.layer_number != self.layer_number:
                raise ValidationError(
                    "Layer number cannot be changed after creation."
                )

            # Layer numbering can no longer change on update, so the
            # sequential-ordering check below only applies to creation.
            return

        if self.layer_number < 1:
            raise ValidationError("Layer number must be at least 1.")

        if not self.engine_id:
            return

        existing_layers = (
            ERPSignatoryLayer.objects
            .filter(engine=self.engine)
            .exclude(pk=self.pk)
            .order_by('layer_number')
        )

        if not existing_layers.exists():
            # First layer must be 1
            if self.layer_number != 1:
                raise ValidationError(
                    "The first layer of an engine must have layer number 1."
                )
            return

        max_layer = existing_layers.last().layer_number

        # Only allow next immediate layer
        if self.layer_number != max_layer + 1:
            raise ValidationError(
                f"Layer number must be {max_layer + 1}. "
                f"Current highest layer is {max_layer}."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def validate_signatories_unique(self, employees):
        """Ensure employees aren't in other layers of the same engine."""
        for employee in employees:
            existing = ERPSignatoryLayer.objects.filter(
                engine=self.engine,
                signatories=employee
            ).exclude(pk=self.pk)
            
            if existing.exists():
                raise ValidationError(
                    f"Employee {employee} is already assigned to layer {existing.first().layer_number}."
                )

    def add_signatories(self, *employees):
        # self.validate_signatories_unique(employees)
        self.signatories.add(*employees)

    def set_signatories(self, employees):
        # self.validate_signatories_unique(employees)
        self.signatories.set(employees)

    @staticmethod
    def get_employee_layer(employee, engine):
        """
        Get the layer in which an employee is assigned for a given engine.
        
        Args:
            employee: The EmployeeModelSnapshot instance
            engine: The ERPSignatoryEngine instance
            
        Returns:
            ERPSignatoryLayer instance if found, None otherwise
        """
        return ERPSignatoryLayer.objects.filter(
            engine=engine,
            signatories__employee_id=employee.employee_id
        ).first()
    
    def delete(self, *args, **kwargs):
        highest_layer = (
            ERPSignatoryLayer.objects
            .filter(engine=self.engine)
            .order_by('-layer_number')
            .first()
        )

        if highest_layer and highest_layer.pk != self.pk:
            raise ValidationError(
                f"Cannot delete Layer {self.layer_number}. "
                f"Delete Layer {highest_layer.layer_number} first."
            )

        super().delete(*args, **kwargs)


class CurrentRoundManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_current_round=True)


class ERPSignatoryApproval(models.Model):
    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Overridden', 'Overridden'),
    ]

    # Link directly to the task
    task_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    task_object_id = models.CharField(max_length=255)
    task = GenericForeignKey('task_content_type', 'task_object_id')

    # Link to which layer this approval is for
    layer = models.ForeignKey(ERPSignatoryLayer, on_delete=models.SET_NULL,null=True, blank=True)
    role_type = models.CharField(max_length=50, null=True, blank=True)  # 'project_manager', 'department_lead', 'signatories'
    role_approvers = models.ManyToManyField(EmployeeModelSnapshot,related_name="erp_signatory_approval_role_approval")
    sequence = models.PositiveIntegerField(default=0)

    approver_employee_id = models.CharField(max_length=255, blank=True,null=True)
    approver_name = models.CharField(max_length=255, blank=True,null=True)
    approver_company = models.CharField(max_length=255, blank=True,null=True)
    approver_department = models.CharField(max_length=255, blank=True,null=True)
    approver_designation = models.CharField(max_length=255, blank=True,null=True)
    
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.TextField(blank=True)
    action_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL,related_name='erp_signatory_approval_action_by')
    action_by_employee_id = models.CharField(max_length=255, blank=True,null=True)
    action_by_name = models.CharField(max_length=255, blank=True,null=True)
    action_by_department = models.CharField(max_length=255, blank=True,null=True)
    action_by_designation = models.CharField(max_length=255, blank=True,null=True)
    action_at = models.DateTimeField(null=True, blank=True)
    meta_data = models.JSONField(default=dict)

    submission_round = models.PositiveIntegerField(default=1)
    is_current_round = models.BooleanField(default=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CurrentRoundManager()
    all_objects = models.Manager()

    #: The task's own (main) status must be one of these for a layer to be approved or
    #: rejected. For an HRM task the main status is HRMTaskSnapshot.status, so HRM's
    #: closing statuses (paid, disbursed, completed, cancelled) block both.
    APPROVABLE_MAIN_STATUSES = (
        'draft', 'pending', 'pending_approval', 'submitted', 'resubmitted', 'rejected',
        'under_review',
    )
    REJECTABLE_MAIN_STATUSES = (
        'draft', 'pending', 'pending_approval', 'submitted', 'resubmitted', 'posted',
        'approved', 'rejected',
    )

    class Meta:
        ordering = ['sequence']
        indexes = [
            models.Index(fields=['task_content_type']),
            models.Index(fields=['task_content_type', 'task_object_id', 'is_current_round']),
        ]

    def _get_engine(self):
        if self.layer:
            return self.layer.engine
        # A row without a layer (line manager, department head, project signatory) runs on
        # the engine of the task's other rows. Paused engines count throughout: pausing one
        # stops new documents, not the approvals already running on it.
        sibling = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            layer__isnull=False,
        ).select_related('layer__engine').first()
        if sibling:
            return sibling.layer.engine
        engines = ERPSignatoryEngine.objects.filter(task_content_type=self.task_content_type)
        company_id = getattr(self.task, 'company_id', None)
        if company_id:
            engines = engines.filter(
                company_id=company_id, task_type_id=getattr(self.task, 'task_type_id', None))
        # A few documents reach their company only through a parent; for those, any engine of
        # the type, as before, since None here would leave the row impossible to action.
        return engines.order_by('-is_active', models.F('location').asc(nulls_first=True), 'pk').first()
        
    def _allows_time_limit(self):
        """
        True only when a configured engine turns the override time window on.

        ``_get_engine()`` legitimately returns None: a record can carry real
        approvals without an engine, because the engine tracks signatories per
        record rather than per configured layer, and migrated history has no
        layer at all. No engine therefore means no time-limit policy - which is
        also the model default - rather than a crash. ``check_override_approve_time``
        already guards the same way.
        """
        engine = self._get_engine()
        return bool(engine and engine.allow_time_limit)

    def _has_role_approver(self, employee):
        """Whether ``employee`` is one of this row's approvers, from the prefetch cache when loaded."""
        prefetched = getattr(self, '_prefetched_objects_cache', {}).get('role_approvers')
        if prefetched is not None:
            return any(approver.employee_id == employee.employee_id for approver in prefetched)
        return self.role_approvers.filter(employee_id=employee.employee_id).exists()

    def can_be_actioned_by(self, employee,allow_time=True, siblings=None):
        """
        ``siblings`` is optional: ``(pk, sequence, status)`` for every current-round row
        of this task, from a caller that already loaded them (a signatory-details read
        deciding every layer of a task at once). The sequence checks are then answered
        from it instead of by a query each. Without it every check queries, as before.
        """
        from django.utils import timezone
        engine = self._get_engine()
        if not engine:
            return False, "No signatory engine found for this task."

        if siblings is None:
            last_sequence = ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id
            ).order_by('-sequence').values_list('sequence', flat=True).first()
        else:
            last_sequence = max((sequence for _, sequence, _ in siblings), default=None)
        if last_sequence and last_sequence > self.sequence:
            if siblings is None:
                last_layer_resolved = not ERPSignatoryApproval.objects.filter(
                    task_content_type=self.task_content_type,
                    task_object_id=self.task_object_id,
                    sequence=last_sequence,
                    status='Pending'
                ).exists()
            else:
                last_layer_resolved = not any(
                    sequence == last_sequence and status == 'Pending'
                    for _, sequence, status in siblings
                )
            if last_layer_resolved:
                return False, "Last Layer already resolved"

        if siblings is None:
            layer_rejected = ERPSignatoryApproval.objects.filter(task_content_type=self.task_content_type,
                                                task_object_id=self.task_object_id,
                                                sequence=self.sequence,
                                                status='Rejected'
                                                ).exclude(pk=self.pk).exists()
        else:
            layer_rejected = any(
                sequence == self.sequence and status == 'Rejected' and pk != self.pk
                for pk, sequence, status in siblings
            )
        if layer_rejected:
            return False, "A signatory in this layer has already rejected."

        if allow_time:
            if self.status in ['Approved', 'Rejected']:
                is_own_row    = self._has_role_approver(employee)
                is_action_taker = self.action_by and self.action_by.employee_id == employee.employee_id
                if not (is_own_row and is_action_taker):
                    return False, f"Approval is already {self.status}."
                if engine.allow_time_limit and engine.time_limit:
                    time_elapsed = timezone.now() - self.action_at
                    if time_elapsed > engine.time_limit:
                        return False, "Time limit to change decision has expired."
                    if not self._is_next_layer_acted(siblings):
                        return True, "Authorized to change decision within time limit."
                    return False, "Cannot change decision. Next layer has already acted."
                return False, f"Approval is already {self.status}."
        
        # Check override capability for lower approvals (must approve in ascending order)
        if engine.allow_roles_to_override and self.status == 'Pending':
            # An employee can sit in several layers, each independently marked
            # can_override. Each such layer grants reach down to (but not above)
            # itself, so we need the nearest override-enabled layer *above*
            # this row's sequence — not just the employee's single lowest layer.
            override_layers = ERPSignatoryLayer.objects.filter(
                engine=engine,
                can_override=True,
                signatories__employee_id=employee.employee_id
            )

            employee_approval = ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id,
                layer__in=override_layers,
                role_approvers__employee_id=employee.employee_id,
                sequence__gt=self.sequence
            ).order_by('sequence').first()

            if employee_approval:
                # Must approve in ascending order - only allow if this is the first pending below employee
                first_pending_below = ERPSignatoryApproval.objects.filter(
                    task_content_type=self.task_content_type,
                    task_object_id=self.task_object_id,
                    sequence__lt=employee_approval.sequence,
                    status='Pending'
                ).order_by('sequence').first()

                if first_pending_below and first_pending_below.pk == self.pk:
                    return True, "Authorized via override permission."
                elif first_pending_below:
                    return False, f"Must approve sequence {first_pending_below.sequence} first before approving this one.\nYou are authorized to approve lower layers."
        
        
        # Normal approval flow
        if self.status != 'Pending':
            return False, f"Approval is already {self.status}."
        
        if not self.is_previous_approved(siblings):
            return False, "Previous approval layer is not yet approved."

        is_approver = self._has_role_approver(employee)
        if not is_approver:
            return False, "You are not an assigned approver for this layer."

        return True, "Authorized to approve."

    @staticmethod
    def can_employee_action_now(employee,task,allow_time):
        content_type = ContentType.objects.get_for_model(task)
        queryset = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            role_approvers__employee_id=employee.employee_id
        ).select_related('layer__engine', 'task_content_type', 'action_by')
        approvals = list(queryset)
        if not approvals:
            return False, "No approvals available for action at this time."

        # Every approval checked belongs to this one task, so its rows are loaded once
        # instead of being re-queried by each check of each approval.
        siblings = list(
            ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(task.pk),
            ).order_by().values_list('pk', 'sequence', 'status')
        )
        for approval in approvals:
            can_action, message = approval.can_be_actioned_by(employee,allow_time, siblings=siblings)
            if can_action:
                return True, message

        return False, "No approvals available for action at this time."

    @staticmethod
    def has_override_reach(employee, task):
        """
        Can ``employee`` act on ``task`` ahead of their turn through an override layer?

        A signatory in a layer marked can_override (engine.allow_roles_to_override) may act
        on pending layers below their own before it is their turn — the same reach
        ``can_be_actioned_by`` grants for approving. ``can_employee_action_now`` only looks
        at the employee's own rows, so it never reports this.
        """
        content_type = ContentType.objects.get_for_model(task)
        own_override_rows = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            role_approvers__employee_id=employee.employee_id,
            layer__can_override=True,
            layer__engine__allow_roles_to_override=True,
        ).values_list('sequence', flat=True)
        highest = max(own_override_rows, default=None)
        if highest is None:
            return False
        return ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            sequence__lt=highest,
            status='Pending',
        ).exists()

    def _is_next_layer_acted(self, siblings=None):
        """Check if the immediate next layer has been acted upon (Approved/Rejected)."""
        if siblings is not None:
            later = [sequence for _, sequence, _ in siblings if sequence > self.sequence]
            if not later:
                return False
            next_sequence = min(later)
            return any(
                sequence == next_sequence and status in ('Approved', 'Rejected')
                for _, sequence, status in siblings
            )
        next_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence__gt=self.sequence
        ).order_by('sequence').values_list('sequence', flat=True).first()
        
        if next_sequence is None:
            # This is the last layer, no next layer to check
            return False
        
        return ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence=next_sequence,
            status__in=['Approved', 'Rejected']
        ).exists()
    
    def get_lower_approvals(self, status=None):

        queryset = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence__lt=self.sequence
        ).order_by('sequence')
        
        if status:
            queryset = queryset.filter(status=status)
        
        return queryset.distinct()
    
    @staticmethod
    def get_employee_approval(employee,task):
        # Find the employee's approval sequence for this task
        content_type = ContentType.objects.get_for_model(task)
        employee_approval = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            role_approvers__employee_id=employee.employee_id
        ).order_by('sequence').first()
        return employee_approval
    
    @staticmethod
    def get_pending_approvals_below_employee(employee, task):
        """
        Get pending approval entries below the employee's layer for a given task.
        Does not include the employee's own layer.
        
        Args:
            employee: The employee to check
            task: The task object
            
        Returns:
            QuerySet of pending ERPSignatoryApproval objects for layers below the employee's layer
        """
        content_type = ContentType.objects.get_for_model(task)
        employee_approval = ERPSignatoryApproval.get_employee_approval(employee,task)
        if not employee_approval:
            return ERPSignatoryApproval.objects.none()
        
        employee_sequence = employee_approval.sequence
        
        # Get all pending approvals with lower sequence (excluding employee's own layer)
        pending_below = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            sequence__lt=employee_sequence,
            status='Pending'
        ).order_by('sequence').distinct()
        
        return pending_below
    
    def is_previous_approved(self, siblings=None):
        if siblings is not None:
            earlier = [sequence for _, sequence, _ in siblings if sequence < self.sequence]
            if not earlier:
                return True
            previous_sequence = max(earlier)
            return all(
                status == 'Approved'
                for _, sequence, status in siblings
                if sequence == previous_sequence
            )
        prev_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence__lt=self.sequence
        ).order_by('-sequence').values_list('sequence', flat=True).first()
        
        if prev_sequence is None:
            return True
        
        return not ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence=prev_sequence,
        ).exclude(status='Approved').exists()
        
    @staticmethod
    def get_current_layer_approval(task):
        content_type = ContentType.objects.get_for_model(task)

        base_qs = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            status='Pending'
        )
        first_sequence = base_qs.order_by('sequence').values_list('sequence', flat=True).first()

        if first_sequence is None:
            return ERPSignatoryApproval.objects.none()

        return base_qs.filter(sequence=first_sequence)
    
    def get_next_approval(self):
        return ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence__gt=self.sequence,
            status='Pending'
        ).order_by('sequence')
    
    def all_layers_approved(self):
        """Check if all layers for this task are approved."""
        return not ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id
        ).exclude(status='Approved').exists()
    
    def any_layers_rejected(self):

        return ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            status='Rejected'  
        ).exists()

    @transaction.atomic
    def approve(self,employee, comments='',auto=False):
        from django.utils import timezone
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        main_status = ERPSignatoryApprovalUtils.get_main_status(self.task_content_type,self.task_object_id)
        if  main_status.lower() not in self.APPROVABLE_MAIN_STATUSES:
            raise ValidationError(f"Already {main_status}. Cannot Approve Now")
        
        if not self._allows_time_limit() and self.status in ['Approved','Rejected']:
            raise ValidationError(f"Already {self.status}")
        
        can_action, message = self.can_be_actioned_by(employee)
        if not can_action:
            raise ValidationError(f"Not Authorized To Approve Now. {message}")

        # An auto-approval follows an approval that already asked.
        if not auto:
            ERPSignatoryApproval._refuse_if_hrm_objects(self.task)
        
        previous_status = self.status
        self.status = 'Approved'
        self.action_by = employee
        self.action_by_employee_id = employee.employee_id
        self.action_by_name = employee.employee_full_name
        self.action_by_department = employee.employee_department_name
        self.action_by_designation = employee.employee_designation_title
        self.action_at = timezone.now()
        self.comments = comments
        self.meta_data.setdefault(f'{timezone.now().isoformat()}', {}).update({
            'employee_id': employee.employee_id,
            'employee_name': employee.employee_full_name,
            'employee_company': employee.company_name,
            'layer_previous_status':previous_status,
            'layer_new_status':self.status,
            'main_approval_status':main_status,
            'role_type': self.role_type,
            'role_approver':self.role_approvers.first().employee_full_name,
            'role_approver_id':self.role_approvers.first().employee_id,
            'layer_number': self.sequence,
            'comment': comments,
            'auto': f"Auto Approved, as approved by other signatory in the same layer" if auto else "Not Auto Approved",
            'changed_from': previous_status if previous_status != 'Pending' else None,
            'override': True if employee != self.role_approvers.first() else False
        })
        self.save()
        if previous_status == 'Pending':
            self._auto_approve_same_layer(employee)
            self._auto_approve_consecutive_layers(employee, comments)
        if self.all_layers_approved() or ERPSignatoryApproval._is_current_approval_last_layer(self):
            ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(self.task_content_type,self.task_object_id, employee.employee_id)

        content_type = self.task_content_type
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f"Approval Required for {model_name}."
        description = f"{model_name} requires approval."

        ERPSignatoryApproval.notify_current_layer(self.task,title,description,model_name)

    def _auto_approve_same_layer(self, approved_by, sequence=None):
        from django.utils import timezone

        target_sequence = self.sequence if sequence is None else sequence

        same_layer_pending = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence=target_sequence,
            status='Pending'
        ).exclude(pk=self.pk)

        for approval in same_layer_pending:
            approval.status = 'Approved'
            approval.action_by = approved_by
            approval.action_at = timezone.now()
            approval.meta_data.setdefault(f'{timezone.now()}', {}).update({
                'employee_id': approved_by.employee_id,
                'employee_name': approved_by.employee_full_name,
                'employee_company': approved_by.company_name,
                'role_type': approval.role_type,
                'layer_number': approval.sequence,
                'comment': '',
                'auto': "Auto Approved, as approved by other signatory in the same layer"
            })
            approval.save()

    def _auto_approve_consecutive_layers(self, employee, comments=''):
        """Cascade approval up through the immediately following layers on which
        the acting employee is also a signatory.

        If an employee sits in consecutive layers (e.g. layers 1, 2, 3 or
        3, 4), approving the lowest one auto-approves each consecutive higher
        layer they are a signatory of. The cascade stops at the first layer
        the employee is not on, or the first gap in sequence numbering.
        """
        from django.utils import timezone

        next_sequences = list(
            ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id,
                sequence__gt=self.sequence,
            ).order_by('sequence').values_list('sequence', flat=True).distinct()
        )

        expected_sequence = self.sequence
        for seq in next_sequences:
            # Only cascade through immediately consecutive layers.
            if seq != expected_sequence + 1:
                break
            expected_sequence = seq

            employee_rows = ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id,
                sequence=seq,
                status='Pending',
                role_approvers__employee_id=employee.employee_id,
            )
            if not employee_rows.exists():
                # Employee is not a signatory on this consecutive layer - stop.
                break

            for approval in employee_rows:
                previous_status = approval.status
                approval.status = 'Approved'
                approval.action_by = employee
                approval.action_by_employee_id = employee.employee_id
                approval.action_by_name = employee.employee_full_name
                approval.action_by_department = employee.employee_department_name
                approval.action_by_designation = employee.employee_designation_title
                approval.action_at = timezone.now()
                approval.comments = comments
                approval.meta_data.setdefault(f'{timezone.now().isoformat()}', {}).update({
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name,
                    'employee_company': employee.company_name,
                    'layer_previous_status': previous_status,
                    'layer_new_status': approval.status,
                    'role_type': approval.role_type,
                    'role_approver': approval.role_approvers.first().employee_full_name,
                    'role_approver_id': approval.role_approvers.first().employee_id,
                    'layer_number': approval.sequence,
                    'comment': comments,
                    'auto': "Auto Approved, as the same signatory approved a lower consecutive layer",
                    'changed_from': None,
                    'override': False,
                })
                approval.save()

            # One signatory approving carries the whole layer - approve the
            # remaining pending signatories of this layer too, same as a
            # normal approval does.
            self._auto_approve_same_layer(employee, sequence=seq)

    @transaction.atomic
    def reject(self,employee, comments=''):
        from django.utils import timezone
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        
        main_status = ERPSignatoryApprovalUtils.get_main_status(self.task_content_type,self.task_object_id)
        if  main_status.lower() not in self.REJECTABLE_MAIN_STATUSES:
            raise ValidationError(f"Already {main_status}. Cannot Reject now")
        
        if not self._allows_time_limit() and self.status == 'Rejected':
            raise ValidationError(f"Already Rejected")
        
        can_action, message = self.can_be_actioned_by(employee)
        if not can_action:
            raise ValidationError(f"Not Authorized To Reject Now. {message}")

        ERPSignatoryApproval._refuse_if_hrm_objects(self.task, rejecting=True)
                
        previous_status = self.status
        self.status = 'Rejected'
        self.action_by = employee
        self.action_by_employee_id = employee.employee_id
        self.action_by_name = employee.employee_full_name
        self.action_by_department = employee.employee_department_name
        self.action_by_designation = employee.employee_designation_title
        self.action_at = timezone.now()
        self.comments = comments
        self.meta_data.setdefault(f'{timezone.now().isoformat()}', {}).update({
            'employee_id': employee.employee_id,
            'employee_name': employee.employee_full_name,
            'employee_company': employee.company_name,
            'layer_previous_status':previous_status,
            'layer_new_status':self.status,
            'main_approval_status':main_status,
            'role_type': self.role_type,
            'role_approver':self.role_approvers.first().employee_full_name,
            'role_approver_id':self.role_approvers.first().employee_id,
            'layer_number': self.sequence,
            'comment': comments,
            'changed_from': previous_status if previous_status != 'Pending' else None,
            'override': True if employee != self.role_approvers.first() else False
        })
        self.save()
        ERPSignatoryApprovalUtils.post_signatory_reject_business_logic(self.task_content_type, self.task_object_id)
    
    @staticmethod
    def notify_current_layer(task,title,description,model_name):
        from hrm_bridge.utils import is_hrm_bridge_content_type, notify_hrm, approver_payload
        from django.contrib.contenttypes.models import ContentType as CT
        if is_hrm_bridge_content_type(CT.objects.get_for_model(task)):
            # HRM owns notification delivery for its own workflows — hand it
            # who's currently pending and let it message them directly,
            # instead of routing through ERP's per-model link table and
            # calling back into HRM's notification endpoint.
            current_approval_layer = ERPSignatoryApproval.get_current_layer_approval(task)
            pending_approvers = [
                approver_payload(layer.role_approvers.first())
                for layer in current_approval_layer
                if layer.role_approvers.exists()
            ]
            notify_hrm(
                task.task_type.key, task.hrm_object_id,
                event='layer_advanced', pending_approvers=pending_approvers,
            )
            return

        current_approval_layer = ERPSignatoryApproval.get_current_layer_approval(task)

        api_endpoint = 'sync_provider/send-notification/'
        notifications = []
        for current_layer in current_approval_layer:
            people = current_layer.role_approvers.first()
            company_id = CompanyModelSnapShot.objects.get(reference_id=people.company_reference_id).id
            link = approval_link(task, model_name, company_id)
            payload = {
                'employee_id':people.employee_id,
                'company_id':people.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            notifications.append((people.employee_id, payload))

        def _send_notifications():
            hrm_server = HRMServiceClient()
            for employee_id, payload in notifications:
                sent_notification = hrm_server.post(api_endpoint,payload)
                if not sent_notification:
                    _signatory_logger.warning(
                        "Signatory notification not sent to %s for task %s",
                        employee_id, task.pk
                    )

        # approve() is atomic: posting from inside it held the transaction open for
        # one HTTP round trip per approver. Send once the decision is committed.
        from django.db import transaction
        if transaction.get_connection().in_atomic_block:
            transaction.on_commit(_send_notifications)
        else:
            _send_notifications()

    @staticmethod
    def _make_approval_row(content_type, task, layer, role_type, sequence, approver, status='Pending'):
        approval = ERPSignatoryApproval.objects.create(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            layer=layer,
            role_type=role_type,
            sequence=sequence,
            status=status,
            approver_employee_id=approver.employee_id,
            approver_name=approver.employee_full_name,
            approver_company=approver.company_name,
            approver_department=approver.employee_department_name,
            approver_designation=approver.employee_designation_title,
        )
        approval.role_approvers.add(approver)
        return approval

    @staticmethod
    def assert_approver_active(approver, role, layer_number=None):
        """Refuse to route an approval to someone who has left.

        Shared by both routes into an approval chain — building one (``create_approvals_
        for_task``) and starting a fresh round on resubmission (``reset_all_approvals``) —
        because a rule enforced on only one of them is not enforced at all: reset clones
        the approvers it finds, so without this a signatory who resigned after the first
        round kept being sent approvals nobody could action.

        The message carries the whole problem, because the person reading it is looking at
        a payroll run (or a purchase order) and has no reason to connect that to somebody
        else's employment status. It used to read only "Employee X is not active. Contact
        Administrator." — which sounded like the employee being *paid* had a problem, never
        said X was an approver, and told the administrator to contact the administrator.
        """
        status = (getattr(approver, 'employee_status', '') or '').strip()
        if status.lower() == 'active':
            return

        where = f"{role} on signatory layer {layer_number}" if layer_number is not None else role
        raise ValidationError(
            f"This cannot be sent for approval: {approver.employee_full_name} "
            f"({approver.employee_id}) is configured as the {where}, but their "
            f"employee status is '{status or 'unknown'}', not Active — an approval "
            f"cannot be routed to someone who has left. Nothing was submitted and "
            f"no approval route was created; the record is unchanged. To fix it, "
            f"open the signatory configuration for this task type and either "
            f"replace {approver.employee_id} on that layer with an active employee "
            f"or remove the layer, then try again."
        )

    @staticmethod
    def create_approvals_for_task(task, engine, context, auto_approve_by_submitter=False):
        '''
        context passing format/requirement
        context = {
            'submitter': employee,      # required only if auto_approve_by_submitter=True
            'project': project,         # required only if engine.allow_project_signatory=True
            'project_managers': [...],  # existing, required only if allow_project_manager_first_signatory=True
        }
        
        '''
        from django.utils import timezone
        from hrm_bridge.utils import is_hrm_bridge_content_type
        try:
            content_type = ContentType.objects.get_for_model(task)
            approvals = []
            context = context or {}

            sequence = 0

            # HRM tasks want the Project Manager layer placed after Department
            # Head; every native ERP task_type keeps the original ordering
            # (Project Manager first). This only reorders where the block
            # runs below — it does not change engine.allow_project_manager_first_signatory
            # gating or its "who" resolution.
            is_hrm_task = is_hrm_bridge_content_type(content_type)

            def _assert_active(approver, role, layer_number=None):
                ERPSignatoryApproval.assert_approver_active(approver, role, layer_number)

            def _create_project_manager_layer():
                nonlocal sequence
                created = False
                if engine.allow_project_manager_first_signatory and context.get('project_managers'):
                    sequence += 1
                    for pm in context['project_managers']:
                        _assert_active(pm, 'project manager')
                        approval = ERPSignatoryApproval._make_approval_row(
                            content_type, task, None, 'project_manager', sequence, pm
                        )
                        approvals.append(approval)
                        created = True
                return created

            project_manager_layer_created = False

            # Submitter — auto-approved, sequence 1. Opt-in per call site.
            if auto_approve_by_submitter:
                submitter = context.get('submitter')
                if not submitter:
                    raise ValidationError("Submitter is required when auto_approve_by_submitter is True.")

                _assert_active(submitter, 'submitter')

                sequence += 1
                now = timezone.now()
                approval = ERPSignatoryApproval._make_approval_row(
                    content_type, task, None, 'submitter', sequence, submitter, status='Approved'
                )
                approval.action_by = submitter
                approval.action_by_employee_id = submitter.employee_id
                approval.action_by_name = submitter.employee_full_name
                approval.action_by_department = submitter.employee_department_name
                approval.action_by_designation = submitter.employee_designation_title
                approval.action_at = now
                approval.comments = 'Auto-approved on submission.'
                approval.meta_data = {
                    now.isoformat(): {
                        'employee_id': submitter.employee_id,
                        'employee_name': submitter.employee_full_name,
                        'employee_company': submitter.company_name,
                        'layer_previous_status': 'Pending',
                        'layer_new_status': 'Approved',
                        'role_type': 'submitter',
                        'layer_number': sequence,
                        'comment': 'Auto-approved on submission.',
                        'auto': 'Auto-approved on submission.',
                    }
                }
                approval.save()
                approvals.append(approval)

            # Project Manager — native ERP task_types keep it here, first,
            # ahead of Line Manager/Department Head (unchanged behavior).
            if not is_hrm_task:
                project_manager_layer_created = _create_project_manager_layer()

            # Line Manager — the caller resolves who the current line
            # manager(s) are itself (e.g. HRM reading its own reporting
            # hierarchy at request time); the engine only gates whether that
            # layer is used.
            line_manager_layer_created = False
            if engine.allow_line_manager_first_signatory and context.get('line_managers'):
                sequence += 1
                for lm in context['line_managers']:
                    _assert_active(lm, 'line manager')
                    approval = ERPSignatoryApproval._make_approval_row(
                        content_type, task, None, 'line_manager', sequence, lm
                    )
                    approvals.append(approval)
                    line_manager_layer_created = True

            # Department Head — same idea, one layer down.
            department_head_layer_created = False
            if engine.allow_department_head_first_signatory and context.get('department_heads'):
                sequence += 1
                for dh in context['department_heads']:
                    _assert_active(dh, 'department head')
                    approval = ERPSignatoryApproval._make_approval_row(
                        content_type, task, None, 'department_head', sequence, dh
                    )
                    approvals.append(approval)
                    department_head_layer_created = True

            # Project Manager — for HRM task_types only, placed after
            # Department Head instead of first.
            if is_hrm_task:
                project_manager_layer_created = _create_project_manager_layer()

            # Project Signatory — the project's own layer chain, inserted before this
            # engine's own layers. Requires the caller to resolve and pass the Project.
            project_layers_created = False
            if engine.allow_project_signatory:
                project = context.get('project')
                if not project:
                    raise ValidationError(
                        "Project is required when the signatory engine has allow_project_signatory enabled."
                    )

                project_layers = project.signatory_layers.order_by('layer_number').prefetch_related('signatories')
                if not project_layers.exists():
                    raise ValidationError("No project signatory layers configured for this project.")

                for layer in project_layers:
                    sequence += 1
                    for signatory in layer.signatories.all():
                        _assert_active(signatory, 'project signatory', layer.layer_number)
                        approval = ERPSignatoryApproval._make_approval_row(
                            content_type, task, None, 'project_signatory', sequence, signatory
                        )
                        approvals.append(approval)
                        project_layers_created = True

            # Engine's own layers — required unless the project signatory,
            # line manager, department head, or project manager sections
            # above already supplied at least one layer.
            if (
                not engine.layers.exists()
                and not project_layers_created
                and not line_manager_layer_created
                and not department_head_layer_created
                and not project_manager_layer_created
            ):
                raise ValidationError("No signatory layers created")

            for layer in engine.layers.order_by('layer_number'):
                sequence += 1
                for signatory in layer.signatories.all():
                    _assert_active(signatory, 'signatory', layer.layer_number)
                    approval = ERPSignatoryApproval._make_approval_row(
                        content_type, task, layer, 'signatory', sequence, signatory
                    )
                    approvals.append(approval)

            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approval Required for {model_name}."
            description = f"{model_name} requires approval."

            ERPSignatoryApproval.notify_current_layer(task,title,description,model_name)
            return approvals
        except ValidationError:
            raise
        except Exception as e:
            raise ValidationError("Error creating approvals for task: " + str(e))
    
    @staticmethod
    def _is_last_layer_signatory(employee,content_type,task_pk):
        last_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=task_pk
        ).order_by('-sequence').values_list('sequence', flat=True).first()
        
        if last_sequence is None:
            return False
        
        return ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=task_pk,
            sequence=last_sequence,
            role_approvers__employee_id=employee.employee_id
        ).exists()

    @staticmethod
    def _is_current_approval_last_layer(approval):
        """
        Returns True only if the approval currently being acted upon
        belongs to the last approval layer for the task.
        """
        last_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=approval.task_content_type,
            task_object_id=approval.task_object_id
        ).order_by('-sequence').values_list('sequence', flat=True).first()

        if last_sequence is None:
            return False

        return approval.sequence == last_sequence

    def _get_last_approval(self):
        return ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id
        ).order_by('-sequence').first()

    @staticmethod
    def get_final_approver(task):
        content_type = ContentType.objects.get_for_model(task)
        last_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk)
        ).order_by('-sequence').values_list('sequence', flat=True).first()

        if last_sequence is None:
            return None

        return ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            sequence=last_sequence,
            status='Approved'
        ).select_related('action_by').order_by('-action_at').first()

    @staticmethod
    def _mark_lower_pending_as_overridden(content_type, task_pk, last_sequence, employee):
        """When the last layer overrides the whole task, any still-Pending lower
        layers are moot — mark them Overridden rather than leaving them Pending."""
        from django.utils import timezone
        now = timezone.now()
        comment = f"Overridden by: {employee.employee_full_name} ({employee.employee_id})"
        lower_pending = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task_pk),
            sequence__lt=last_sequence,
            status='Pending'
        )
        for approval in lower_pending:
            approval.status = 'Overridden'
            approval.action_by = employee
            approval.action_by_employee_id = employee.employee_id
            approval.action_by_name = employee.employee_full_name
            approval.action_by_department = employee.employee_department_name
            approval.action_by_designation = employee.employee_designation_title
            approval.action_at = now
            approval.comments = comment
            approval.meta_data[now.isoformat()] = {
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name,
                'employee_company': employee.company_name,
                'layer_previous_status': 'Pending',
                'layer_new_status': 'Overridden',
                'role_type': approval.role_type,
                'layer_number': approval.sequence,
                'comment': comment,
                'override': True,
                'override_action': 'Overridden',
            }
            approval.save()

    @staticmethod
    def _refuse_if_hrm_task_closed(task, allowed_main_statuses, action):
        """
        Hold overrides of an HRM task to the same main-status rule approve()/reject() apply.

        The overrides never checked the task's own status, so a last-layer signatory could
        approve a payroll run HRM had already paid, and HRM would be told to run approval
        a second time. Limited to HRM tasks: ERP-native overrides keep their existing
        behaviour.
        """
        from hrm_bridge.utils import is_hrm_bridge_content_type
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils

        content_type = ContentType.objects.get_for_model(task)
        if not is_hrm_bridge_content_type(content_type):
            return
        main_status = ERPSignatoryApprovalUtils.get_main_status(content_type, str(task.pk))
        if main_status.lower() not in allowed_main_statuses:
            raise ValidationError(f"Already {main_status}. Cannot {action} Now")

    @staticmethod
    def _refuse_if_hrm_objects(task, rejecting=False):
        """
        Let HRM veto approving or rejecting one of its tasks. HRM owns the record behind it and can know
        what ERP cannot — e.g. that a salary advance's period has already been paid out.
        ERP-native tasks are untouched.
        """
        from hrm_bridge.utils import (
            hrm_approval_refusal, hrm_rejection_refusal, is_hrm_bridge_content_type,
        )

        if task is None or not is_hrm_bridge_content_type(ContentType.objects.get_for_model(task)):
            return
        reason = hrm_rejection_refusal(task) if rejecting else hrm_approval_refusal(task)
        if reason:
            raise ValidationError(reason)

    @classmethod
    @transaction.atomic
    def override_approve(cls, task, employee, comments=''):
        cls._refuse_if_hrm_task_closed(task, cls.APPROVABLE_MAIN_STATUSES, 'Approve')
        cls._refuse_if_hrm_objects(task)
        from django.utils import timezone
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        
        if hasattr(task, 'get_approval_version'):
            task = task.get_approval_version()

        content_type = ContentType.objects.get_for_model(task)
        last_sequence = cls.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk)
        ).order_by('-sequence').values_list('sequence', flat=True).first()

        if last_sequence is None:
            raise ValidationError("No approvals found for this task.")

        last_layer_approvals = cls.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            sequence=last_sequence
        )

        last_approval = last_layer_approvals.filter(
            role_approvers__employee_id=employee.employee_id
        ).first()
        
        if not last_approval:
            raise ValidationError("No approvals found for this task.")
        
        engine = last_approval._get_engine()
        ERPSignatoryApproval.check_override_approve_time(last_approval,engine)
                
        if not ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,task.pk):
            raise ValidationError("Only last layer signatories can override.")
        
        if not last_approval._allows_time_limit() and last_approval.status == 'Approved':
            raise ValidationError("Already Approved")
        
        main_status = ERPSignatoryApprovalUtils.get_main_status(content_type,str(task.pk))

        for approval in last_layer_approvals:
            layer_previous_status = approval.status
            approval.status = 'Approved'  
            approval.action_by = employee
            approval.action_by_employee_id = employee.employee_id
            approval.action_by_name = employee.employee_full_name
            approval.action_by_department = employee.employee_department_name
            approval.action_by_designation = employee.employee_designation_title
            approval.action_at = timezone.now()
            approval.comments = comments
            approval.meta_data[timezone.now().isoformat()] = {
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name,
                'employee_company': employee.company_name,
                'layer_previous_status': layer_previous_status,
                'layer_new_status': 'Approved',  
                'main_approval_status': main_status,
                'role_type': approval.role_type,
                'role_approver': approval.role_approvers.first().employee_full_name,
                'role_approver_id': approval.role_approvers.first().employee_id,
                'layer_number': approval.sequence,
                'comment': comments,
                'override': True,
                'override_action': 'Approved',  
            }
            approval.save()
        ERPSignatoryApproval._mark_lower_pending_as_overridden(content_type, task.pk, last_sequence, employee)
        ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(content_type,str(task.pk), employee.employee_id)
        return last_approval

    @classmethod
    @transaction.atomic
    def override_reject(cls, task, employee, comments=''):
        """Override entire task to Rejected. Only last layer signatories can do this."""
        cls._refuse_if_hrm_task_closed(task, cls.REJECTABLE_MAIN_STATUSES, 'Reject')
        from django.utils import timezone
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        
        if hasattr(task, 'get_approval_version'):
            task = task.get_approval_version()
            
        content_type = ContentType.objects.get_for_model(task)
        last_sequence = cls.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk)
        ).order_by('-sequence').values_list('sequence', flat=True).first()

        if last_sequence is None:
            raise ValidationError("No approvals found for this task.")

        last_layer_approvals = cls.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk),
            sequence=last_sequence
        )

        last_approval = last_layer_approvals.filter(
            role_approvers__employee_id=employee.employee_id
        ).first()
        
        if not last_approval:
            raise ValidationError("No approvals found for this task.")
        
        engine = last_approval._get_engine()
        ERPSignatoryApproval.check_override_approve_time(last_approval,engine)
        
        if not ERPSignatoryApproval._is_last_layer_signatory(employee,content_type,task.pk):
            raise ValidationError("Only last layer signatories can override.")
        
        if not last_approval._allows_time_limit() and last_approval.status == 'Rejected':
            raise ValidationError("Already Rejected")

        cls._refuse_if_hrm_objects(task, rejecting=True)
        
        main_status = ERPSignatoryApprovalUtils.get_main_status(content_type,str(task.pk))
        
        for approval in last_layer_approvals:
            layer_previous_status = approval.status
            approval.status = 'Rejected'
            approval.action_by = employee
            approval.action_by_employee_id = employee.employee_id
            approval.action_by_name = employee.employee_full_name
            approval.action_by_department = employee.employee_department_name
            approval.action_by_designation = employee.employee_designation_title
            approval.action_at = timezone.now()
            approval.comments = comments
            approval.meta_data[timezone.now().isoformat()] = {
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name,
                'employee_company': employee.company_name,
                'layer_previous_status': layer_previous_status,
                'layer_new_status': 'Rejected',
                'main_approval_status': main_status,
                'role_type': approval.role_type,
                'role_approver': approval.role_approvers.first().employee_full_name,
                'role_approver_id': approval.role_approvers.first().employee_id,
                'layer_number': approval.sequence,
                'comment': comments,
                'override': True,
                'override_action': 'Rejected'
            }
            approval.save()
        ERPSignatoryApproval._mark_lower_pending_as_overridden(content_type, task.pk, last_sequence, employee)
        ERPSignatoryApprovalUtils.post_signatory_reject_business_logic(content_type,str(task.pk))
        return last_approval
    
    @staticmethod
    def check_override_approve_time(approval,engine):
        from django.utils import timezone
        if approval.status in ['Approved', 'Rejected'] and approval.action_at:
            if engine and engine.allow_time_limit and engine.time_limit:
                time_elapsed = timezone.now() - approval.action_at
                if time_elapsed > engine.time_limit:
                    raise ValidationError("Time limit to override has expired.")
    
    @staticmethod
    def delete_all_approvals(task):
        try:
            content_type = ContentType.objects.get_for_model(task)
            approvals = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(task.pk)
            )
            if any(approval.status == 'Approved' for approval in approvals):
                return False, "Some Layers has already Approved"
            approvals.delete()
            return True, "All Layers Deleted"
        except ContentType.DoesNotExist:
            return False, "No Content Type Found"
        except Exception:
            return False, "Error while deleting all approval"
        
    @staticmethod
    def reset_all_approvals(task):
        from django.utils import timezone
        try:
            content_type = ContentType.objects.get_for_model(task)
            current_approvals = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(task.pk)
            )
            if not current_approvals.exists():
                return False, "No approvals found to reset."

            current_round = current_approvals.aggregate(
                max_round=models.Max('submission_round')
            )['max_round'] or 1
            new_round = current_round + 1

            # Capture M2M data via direct DB queries before any modification
            approval_snapshots = [
                (approval, list(approval.role_approvers.all()))
                for approval in current_approvals
            ]

            current_approvals.update(is_current_round=False)

            now = timezone.now()
            for old, role_approvers in approval_snapshots:
                is_submitter_layer = old.role_type == 'submitter'

                # The new round asks these people to act again, so they have to still be
                # here. Cloning the old round unchecked kept routing approvals to whoever
                # had left since it was raised, and nothing on the task ever said why it
                # would not move. The submitter is exempt: they already acted, and their
                # row is carried over as auto-approved rather than re-requested.
                if not is_submitter_layer:
                    for approver in role_approvers:
                        ERPSignatoryApproval.assert_approver_active(
                            approver,
                            old.role_type or 'signatory',
                            getattr(old.layer, 'layer_number', None),
                        )
                new_approval = ERPSignatoryApproval(
                    task_content_type=old.task_content_type,
                    task_object_id=old.task_object_id,
                    layer=old.layer,
                    role_type=old.role_type,
                    sequence=old.sequence,
                    approver_employee_id=old.approver_employee_id,
                    approver_name=old.approver_name,
                    approver_company=old.approver_company,
                    approver_department=old.approver_department,
                    approver_designation=old.approver_designation,
                    status='Approved' if is_submitter_layer else 'Pending',
                    comments='Auto-approved on resubmission.' if is_submitter_layer else '',
                    meta_data={},
                    submission_round=new_round,
                    is_current_round=True,
                )
                if is_submitter_layer:
                    new_approval.action_by = old.action_by
                    new_approval.action_by_employee_id = old.action_by_employee_id
                    new_approval.action_by_name = old.action_by_name
                    new_approval.action_by_department = old.action_by_department
                    new_approval.action_by_designation = old.action_by_designation
                    new_approval.action_at = now
                    new_approval.meta_data = {
                        now.isoformat(): {
                            'employee_id': old.action_by_employee_id,
                            'employee_name': old.action_by_name,
                            'layer_previous_status': 'Pending',
                            'layer_new_status': 'Approved',
                            'role_type': 'submitter',
                            'layer_number': old.sequence,
                            'comment': 'Auto-approved on resubmission.',
                            'auto': 'Auto-approved on resubmission.',
                        }
                    }
                new_approval.save()
                new_approval.role_approvers.set(role_approvers)

            return True, "New approval round created."
        except ContentType.DoesNotExist:
            return False, "No Content Type Found"
        except ValidationError:
            # An approver who has left. That message names the person, their layer and what
            # to change, so it has to reach the caller intact instead of being flattened
            # into the generic "Error while creating new approval round" below.
            raise
        except Exception:
            return False, "Error while creating new approval round."
        
    @staticmethod
    def get_task_status(task):
        content_type = ContentType.objects.get_for_model(task)
        approvals = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(task.pk)
        )
        
        if not approvals.exists():
            return 'Unknown'
        
        # Check last layer for override
        last_sequence = approvals.order_by('-sequence').values_list('sequence', flat=True).first()
        last_layer_approvals = approvals.filter(sequence=last_sequence)
        
        for approval in last_layer_approvals:
            if approval.meta_data.get('override') or \
            any(v.get('override') for v in approval.meta_data.values() if isinstance(v, dict)):
                return approval.status
        
        if approvals.filter(status='Rejected').exists():
            return 'Rejected'
        if approvals.filter(status='Pending').exists():
            return 'In Progress'
        if not approvals.exclude(status='Approved').exists():
            return 'Approved'
        return 'Unknown'