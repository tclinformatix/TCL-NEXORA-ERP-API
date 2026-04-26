from django.db import models
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from django.utils.text import capfirst
from sync_consumer.utils import HRMServiceClient
from django.db import transaction

NOTIFICATION_APPROVAL_LINK_DICT = {
    'Voucher': 'accounting/voucher-details/{id}/',
    'BOQ Budget Version': 'project-management/budget-management/budget-items/{id}?company_id={company_id}',
    'Asset Request': 'asset-management/asset-requests/{id}/',
}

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
    
    name = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    # time frame for each approval to change decision
    allow_time_limit = models.BooleanField(default=False)
    time_limit = models.DurationField(null=True,blank=True)
    
    # Configurable options which can be added for more
    allow_project_manager_first_signatory = models.BooleanField(default=False)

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
        unique_together = ['company', 'location', 'task_content_type']

    def __str__(self):
        return f"{self.company} - {self.task_content_type.model} Signatory Engine"
    
    def get_layers_ordered(self):
        return self.layers.order_by('layer_number')
    
    def get_highest_layer_number(self):
        highest = self.layers.order_by('-layer_number').first()
        return highest.layer_number if highest else 0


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
        
        if self.layer_number < 1:
            raise ValidationError("Layer number must be at least 1.")
        
        # Validate sequential layers
        if self.engine_id:
            existing_layers = ERPSignatoryLayer.objects.filter(
                engine=self.engine
            ).exclude(pk=self.pk).order_by('layer_number')
            
            if existing_layers.exists():
                max_layer = existing_layers.last().layer_number
                if self.layer_number > max_layer + 1:
                    raise ValidationError(
                        f"Layer number must be sequential. Expected {max_layer + 1} or less, got {self.layer_number}."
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
        self.validate_signatories_unique(employees)
        self.signatories.add(*employees)

    def set_signatories(self, employees):
        self.validate_signatories_unique(employees)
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


class ERPSignatoryApproval(models.Model):
    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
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

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sequence']
        indexes = [
            models.Index(
                fields=['task_content_type']
            ),
        ]

    def _get_engine(self):
        if self.layer:
            return self.layer.engine
        try:
            return ERPSignatoryEngine.objects.filter(
                task_content_type=self.task_content_type
            ).first()
        except:
            return None

    def can_be_actioned_by(self, employee,allow_time=True):
        from django.utils import timezone
        engine = self._get_engine()
        if not engine:
            return False, "No signatory engine found for this task."

        last_sequence = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id
        ).order_by('-sequence').values_list('sequence', flat=True).first()
        if last_sequence and last_sequence > self.sequence:
            last_layer_resolved = not ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id,
                sequence=last_sequence,
                status='Pending'
            ).exists()
            if last_layer_resolved:
                return False, "Last Layer already resolved"

        if ERPSignatoryApproval.objects.filter(task_content_type=self.task_content_type,
                                            task_object_id=self.task_object_id,
                                            sequence=self.sequence,
                                            status='Rejected'
                                            ).exclude(pk=self.pk).exists():
            return False, "A signatory in this layer has already rejected."
        
        if engine.allow_time_limit and engine.allow_roles_to_override:
            employee_layer = ERPSignatoryLayer.get_employee_layer(employee, engine)
            employee_approval = ERPSignatoryApproval.objects.filter(
                task_content_type=self.task_content_type,
                task_object_id=self.task_object_id,
                role_approvers__employee_id=employee.employee_id
            ).order_by('sequence').first()

            # ── Already acted (Approved/Rejected) ──
            if allow_time and self.status in ['Approved', 'Rejected']:
                is_own_row = self.role_approvers.filter(employee_id=employee.employee_id).exists()
                is_action_taker = self.action_by and self.action_by.employee_id == employee.employee_id

                # A) Employee changing their OWN previous decision
                if is_own_row and is_action_taker:
                    if engine.time_limit:
                        time_elapsed = timezone.now() - self.action_at
                        if time_elapsed > engine.time_limit:
                            return False, "Time limit to change decision has expired."
                        if not self._is_next_layer_acted():
                            return True, "Authorized to change decision within time limit."
                        return False, "Cannot change decision. Next layer has already acted."
                    return False, f"Approval is already {self.status}."

                # B) Higher-layer overrider changing a LOWER layer's decision
                if employee_layer and employee_layer.can_override and employee_approval:
                    if self.sequence < employee_approval.sequence:
                        if self.action_at and engine.time_limit:
                            time_elapsed = timezone.now() - self.action_at
                            if time_elapsed > engine.time_limit:
                                return False, "Time limit to override this layer has expired."
                        if not self._is_next_layer_acted():
                            return True, "Authorized to override-change within time limit."
                        return False, "Cannot override. Next layer has already acted."

                return False, f"Approval is already {self.status}."

            # ── Pending ──
            if self.status == 'Pending' and employee_layer and employee_layer.can_override and employee_approval:
                # Called on a LOWER layer's pending approval
                if self.sequence < employee_approval.sequence:
                    first_pending_below = ERPSignatoryApproval.objects.filter(
                        task_content_type=self.task_content_type,
                        task_object_id=self.task_object_id,
                        sequence__lt=employee_approval.sequence,
                        status='Pending'
                    ).order_by('sequence').first()

                    if first_pending_below and first_pending_below.pk == self.pk:
                        return True, "Authorized via override permission."
                    elif first_pending_below:
                        return False, (
                            f"Must approve sequence {first_pending_below.sequence} first.\n"
                            f"You are authorized to approve lower layers."
                        )

                # Called on employee's OWN row while lower layers still pending
                elif self.sequence == employee_approval.sequence:
                    first_pending_below = ERPSignatoryApproval.objects.filter(
                        task_content_type=self.task_content_type,
                        task_object_id=self.task_object_id,
                        sequence__lt=employee_approval.sequence,
                        status='Pending'
                    ).order_by('sequence').first()

                    if first_pending_below:
                        return False, (
                            f"Previous layer (sequence {first_pending_below.sequence}) "
                            f"is still pending. You can override-approve it first."
                        )

        # ═══════════════════════════════════════════════════════════════
        # BLOCK 2: Only time-limit enabled (no override)
        # ═══════════════════════════════════════════════════════════════
        elif engine.allow_time_limit and not engine.allow_roles_to_override:
            if allow_time and self.status in ['Approved', 'Rejected']:
                is_own_row = self.role_approvers.filter(employee_id=employee.employee_id).exists()
                is_action_taker = self.action_by and self.action_by.employee_id == employee.employee_id

                if not (is_own_row and is_action_taker):
                    return False, f"Approval is already {self.status}."

                if engine.time_limit:
                    time_elapsed = timezone.now() - self.action_at
                    if time_elapsed > engine.time_limit:
                        return False, "Time limit to change decision has expired."
                    if not self._is_next_layer_acted():
                        return True, "Authorized to change decision within time limit."
                    return False, "Cannot change decision. Next layer has already acted."

                return False, f"Approval is already {self.status}."

        # ═══════════════════════════════════════════════════════════════
        # BLOCK 3: Only override enabled (no time-limit)
        # ═══════════════════════════════════════════════════════════════
        elif engine.allow_roles_to_override and not engine.allow_time_limit:
            # Already acted — no time window to change, so block immediately
            if self.status in ['Approved', 'Rejected']:
                return False, f"Approval is already {self.status}."

            if self.status == 'Pending':
                employee_layer = ERPSignatoryLayer.get_employee_layer(employee, engine)
                if employee_layer and employee_layer.can_override:
                    employee_approval = ERPSignatoryApproval.objects.filter(
                        task_content_type=self.task_content_type,
                        task_object_id=self.task_object_id,
                        role_approvers__employee_id=employee.employee_id
                    ).order_by('sequence').first()

                    if employee_approval:
                        # Called on a LOWER layer's pending approval
                        if self.sequence < employee_approval.sequence:
                            first_pending_below = ERPSignatoryApproval.objects.filter(
                                task_content_type=self.task_content_type,
                                task_object_id=self.task_object_id,
                                sequence__lt=employee_approval.sequence,
                                status='Pending'
                            ).order_by('sequence').first()

                            if first_pending_below and first_pending_below.pk == self.pk:
                                return True, "Authorized via override permission."
                            elif first_pending_below:
                                return False, (
                                    f"Must approve sequence {first_pending_below.sequence} first.\n"
                                    f"You are authorized to approve lower layers."
                                )

                        # Called on employee's OWN row while lower layers still pending
                        elif self.sequence == employee_approval.sequence:
                            first_pending_below = ERPSignatoryApproval.objects.filter(
                                task_content_type=self.task_content_type,
                                task_object_id=self.task_object_id,
                                sequence__lt=employee_approval.sequence,
                                status='Pending'
                            ).order_by('sequence').first()

                            if first_pending_below:
                                return False, (
                                    f"Previous layer (sequence {first_pending_below.sequence}) "
                                    f"is still pending. You can override-approve it first."
                                )
        
        # if allow_time:
        #     if self.status in ['Approved', 'Rejected']:
        #         is_own_row    = self.role_approvers.filter(employee_id=employee.employee_id).exists()
        #         is_action_taker = self.action_by and self.action_by.employee_id == employee.employee_id
        #         if not (is_own_row and is_action_taker):
        #             return False, f"Approval is already {self.status}."
        #         if engine.allow_time_limit and engine.time_limit:
        #             time_elapsed = timezone.now() - self.action_at
        #             if time_elapsed > engine.time_limit:
        #                 return False, "Time limit to change decision has expired."
        #             if not self._is_next_layer_acted():
        #                 return True, "Authorized to change decision within time limit."
        #             return False, "Cannot change decision. Next layer has already acted."
        #         return False, f"Approval is already {self.status}."
        
        # # Check override capability for lower approvals (must approve in ascending order)
        # if engine.allow_roles_to_override and self.status == 'Pending':
        #     employee_layer = ERPSignatoryLayer.get_employee_layer(employee, engine)
        #     if employee_layer and employee_layer.can_override:
        #         # Get employee's own approval sequence
        #         employee_approval = ERPSignatoryApproval.objects.filter(
        #             task_content_type=self.task_content_type,
        #             task_object_id=self.task_object_id,
        #             role_approvers__employee_id=employee.employee_id
        #         ).order_by('sequence').first()
                
        #         if employee_approval and self.sequence < employee_approval.sequence:
        #             # Must approve in ascending order - only allow if this is the first pending below employee
        #             first_pending_below = ERPSignatoryApproval.objects.filter(
        #                 task_content_type=self.task_content_type,
        #                 task_object_id=self.task_object_id,
        #                 sequence__lt=employee_approval.sequence,
        #                 status='Pending'
        #             ).order_by('sequence').first()
                    
        #             if first_pending_below and first_pending_below.pk == self.pk:
        #                 return True, "Authorized via override permission."
        #             elif first_pending_below:
        #                 return False, f"Must approve sequence {first_pending_below.sequence} first before approving this one.\nYou are authorized to approve lower layers."
        
        
        # Normal approval flow
        if self.status != 'Pending':
            return False, f"Approval is already {self.status}."
        
        if not self.is_previous_approved():
            return False, "Previous approval layer is not yet approved."
        
        is_approver = self.role_approvers.filter(employee_id=employee.employee_id).exists()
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
        )
        
        for approval in queryset:
            can_action, message = approval.can_be_actioned_by(employee,allow_time)
            if can_action:
                return True, message
        
        return False, "No approvals available for action at this time."
    
    def _is_next_layer_acted(self):
        """Check if the immediate next layer has been acted upon (Approved/Rejected)."""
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
    
    def is_previous_approved(self):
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
        if  main_status.lower() not in ['draft','pending','submitted','resubmitted']:
            raise ValidationError(f"Already {main_status}. Cannot Approve Now")
        
        engine = self._get_engine()
        if not engine.allow_time_limit and self.status in ['Approved','Rejected']:
            raise ValidationError(f"Already {self.status}")
        
        can_action, message = self.can_be_actioned_by(employee)
        if not can_action:
            raise ValidationError(f"Not Authorized To Approve Now. {message}")
        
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
        if self.all_layers_approved() or ERPSignatoryApproval._is_last_layer_signatory(employee,self.task_content_type,self.task_object_id):
            ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(self.task_content_type,self.task_object_id)

        content_type = self.task_content_type
        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f"Approval Required for {model_name}."
        description = f"{model_name} requires approval."

        ERPSignatoryApproval.notify_current_layer(self.task,title,description,model_name)

    def _auto_approve_same_layer(self, approved_by):
        from django.utils import timezone
        
        same_layer_pending = ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id,
            sequence=self.sequence,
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

    @transaction.atomic
    def reject(self,employee, comments=''):
        from django.utils import timezone
        from .erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        
        main_status = ERPSignatoryApprovalUtils.get_main_status(self.task_content_type,self.task_object_id)
        if  main_status.lower() not in ['draft','pending','submitted','resubmitted','posted']:
            raise ValidationError(f"Already {main_status}. Cannot Reject now")
        
        engine = self._get_engine()
        if not engine.allow_time_limit and self.status == 'Rejected':
            raise ValidationError(f"Already Rejected")
        
        can_action, message = self.can_be_actioned_by(employee)
        if not can_action:
            raise ValidationError(f"Not Authorized To Reject Now. {message}")
                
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

        hrm_server = HRMServiceClient()
        current_approval_layer = ERPSignatoryApproval.get_current_layer_approval(task)

        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get(model_name)

        api_endpoint = 'sync_provider/send-notification/'
        notification_id = (
            task.get_notification_id()
            if hasattr(task, 'get_notification_id')
            else task.pk
        )
        for current_layer in current_approval_layer:
            people = current_layer.role_approvers.first()
            company_id = CompanyModelSnapShot.objects.get(reference_id=people.company_reference_id).id
            if not path_template:
                raise ValidationError("Notification link not created")
            format_data = {
                "id": notification_id,
                "company_id": company_id
            }
            try:
                path = path_template.format(**format_data)
            except KeyError as e:
                raise ValidationError(f"Missing key in URL template: {e}")
            
            link = f"{path}"
            payload = {
                'employee_id':people.employee_id,
                'company_id':people.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            sent_notification = hrm_server.post(api_endpoint,payload)
            if not sent_notification:
                raise ValidationError("Notification not sent")

    @staticmethod
    def create_approvals_for_task(task, engine,context):
        content_type = ContentType.objects.get_for_model(task)
        approvals = []
        context = context or {}
        
        sequence = 0
        
        # Role-based approvals
        if engine.allow_project_manager_first_signatory and context.get('project_managers'):
            sequence += 1
            for pm in context['project_managers']:
                approval = ERPSignatoryApproval.objects.create(
                    task_content_type=content_type,
                    task_object_id=str(task.pk),
                    layer=None,
                    role_type='project_manager',
                    sequence=sequence,
                    status='Pending',
                    approver_employee_id=pm.employee_id,
                    approver_name=pm.employee_full_name,
                    approver_company=pm.company_name,
                    approver_department = pm.employee_department_name,
                    approver_designation = pm.employee_designation_title
                )
                approval.role_approvers.add(pm)
                approvals.append(approval)
        
        # Layer-based approvals
        if not engine.layers.exists():
            raise ValidationError("No signatory layers created")
    
        for layer in engine.layers.order_by('layer_number'):
            sequence += 1
            for signatory in layer.signatories.all():
                approval = ERPSignatoryApproval.objects.create(
                    task_content_type=content_type,
                    task_object_id=str(task.pk),
                    layer=layer,
                    role_type='signatory',
                    sequence=sequence,
                    status='Pending',
                    approver_employee_id=signatory.employee_id,
                    approver_name=signatory.employee_full_name,
                    approver_company=signatory.company_name,
                    approver_department = signatory.employee_department_name,
                    approver_designation = signatory.employee_designation_title
                )
                approval.role_approvers.add(signatory)
                approvals.append(approval)

        model_name = capfirst(content_type.model_class()._meta.verbose_name)
        title = f"Approval Required for {model_name}."
        description = f"{model_name} requires approval."

        ERPSignatoryApproval.notify_current_layer(task,title,description,model_name)
        return approvals
    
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

    def _get_last_approval(self):
        return ERPSignatoryApproval.objects.filter(
            task_content_type=self.task_content_type,
            task_object_id=self.task_object_id
        ).order_by('-sequence').first()

    @classmethod
    @transaction.atomic
    def override_approve(cls, task, employee, comments=''):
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
        
        if not engine.allow_time_limit and last_approval.status == 'Approved':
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
        ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(content_type,str(task.pk))
        return last_approval

    @classmethod
    @transaction.atomic
    def override_reject(cls, task, employee, comments=''):
        """Override entire task to Rejected. Only last layer signatories can do this."""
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
        
        if not engine.allow_time_limit and last_approval.status == 'Rejected':
            raise ValidationError("Already Rejected")
        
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